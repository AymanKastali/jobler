# Milestone 1 — One Source, End to End: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One Search works end to end. `POST /searches` fetches from Himalayas, stores the Jobs in Postgres and returns them, and `GET /jobs` lists them.

**Architecture:** There are four parts: A Fetch, B Store, C Search, D API.
- Each part ends green and is committed once the owner has reviewed it.
- Every collaborator that may vary is a `Protocol`: `JsonFetcher`, `SourceAdapter` and `JobStore`.
- Concrete classes meet only in the API's lifespan, which is the composition root.
- Each outside library is imported only by its wrapper module, and import-linter enforces it.

**Tech Stack:** Python 3.14, httpx and respx, SQLModel on async SQLAlchemy 2 with psycopg 3, Alembic, pydantic-settings, FastAPI and uvicorn, pytest with asyncio in auto mode.

**Spec:** [`docs/superpowers/specs/2026-12-14-milestone-1-one-source-end-to-end-design.md`](../specs/2026-12-14-milestone-1-one-source-end-to-end-design.md)

## Starting point

The branch `feat/himalayas-source`, cut from `main` at `2e5db16`, holds a draft of part A. The draft is uncommitted, and its new files are intent-to-add (`git add -N`). This plan keeps that code and changes it.

| File (draft) | State |
|---|---|
| `src/jobler/infrastructure/__init__.py`, `http_client.py` | `PacedHttpClient`, `HttpFetchError`; 12 tests in `tests/infrastructure/test_http_client.py` |
| `src/jobler/contexts/job_discovery/source_adapter.py` | `SourceAdapter`, `SourceTerms`, `SourceFetchError` |
| `src/jobler/contexts/job_discovery/sources/__init__.py`, `himalayas.py` | `HimalayasAdapter(http_client: PacedHttpClient)`, `HIMALAYAS_TERMS` |
| `tests/contexts/job_discovery/source_adapter_contract.py` | `SourceAdapterContract`, with 4 tests |
| `tests/contexts/job_discovery/test_himalayas_adapter.py` | The contract run plus the Himalayas-specific tests |
| `pyproject.toml` | The "Only the HTTP client imports httpx" contract |
| `docs/roadmap.md`, the models spec | Edited to point at the Himalayas spec |
| `docs/superpowers/specs/2026-12-14-himalayas-source-design.md`, `docs/superpowers/plans/2026-12-14-himalayas-source.md` | Superseded by the milestone spec |

**Leave these alone:** the owner's own uncommitted changes to `.gitignore`, `docker-compose.yml` and `.claude/`. Never stage them.

## Global Constraints

- Python 3.14 only. Use PEP 695 generics, `type` aliases and PEP 649 annotations, and never `from __future__ import annotations`.
- Load the `clean-code` skill before writing `src/`. Names come from `CONTEXT.md`. `StoredJob` and `JsonFetcher` are technical terms, not domain terms.
- Each outside library is imported only by its wrapper module:
  - httpx: only `infrastructure/http_client.py`;
  - SQLModel, SQLAlchemy and psycopg: only `infrastructure/database.py` and `contexts/job_discovery/postgres_job_store.py`;
  - FastAPI: only `interfaces/api`;
  - pydantic-settings: only `settings.py`.
- The workflow, the adapter and the handlers name Protocols. Only the composition root names concrete classes.
- No unit test touches the network or Postgres. The Postgres tests are marked `postgres`, run against `JOBLER_TEST_DATABASE_URL`, and are skipped when it is unset.
- Tests never read `.env` and never construct `Settings` from it.
- Don't add new dependencies. Everything needed is in `pyproject.toml`; FastAPI's `TestClient` uses httpx, which is already there.
- **Commits:**
  - Never commit before the owner has reviewed the change.
  - Parts A and B went out as their own PRs (#5, #6), which split one milestone into too many reviews. From Part C on, the rest of the milestone is one branch with one review checkpoint at the end (Checkpoint D):
    1. run the clean-code-reviewer agent and fix what holds up;
    2. run `make check`;
    3. stop and ask the owner to review;
    4. commit only after they approve.
  - End every commit message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **The gate:**
  - `make check` runs prek, which skips untracked files, so `git add` the task's files first.
  - The editor's import sorting can disagree with ruff. Ruff wins: re-stage after it reformats.
- `filterwarnings = ["error"]` is on, so a library deprecation warning fails the test. Fix the call; don't silence the warning.
- Check every library call against current docs (Context7) before writing it:
  - the SQLAlchemy Postgres upsert;
  - the Alembic async `env.py`;
  - pydantic-settings' `SettingsConfigDict`;
  - FastAPI's lifespan and `dependency_overrides`;
  - how import-linter's `protected` contract lists several importers.

## Review Focus

These are the inputs most likely to hurt the Candidate that the spec implies but does not spell out. Each has its test in the task named.

1. **Two Searches save the same new Listing at the same moment.** Expect one Job, not two, and no error. (Task 7)
2. **Himalayas returns a job whose `expiryDate` has already passed.** Expect it not to be stored and not to be returned. (Task 9)
3. **One request gets a 429, then another request on the same client follows.** Expect the second to wait out `Retry-After`, even when the first ended in an error. (Task 3)
4. **The test database URL points at the Candidate's `jobler` database.** Expect the fixture to refuse it before it empties a table. (Task 7)
5. **Postgres is down when `POST /searches` arrives.** Expect a 500 with a plain body, and no traceback in the response. (Task 10)

---

## Part A — Fetch

### Task 1: Branch and docs housekeeping

**Files:**
- Delete: `docs/superpowers/specs/2026-12-14-himalayas-source-design.md`, `docs/superpowers/plans/2026-12-14-himalayas-source.md`
- Modify: `docs/roadmap.md`, `docs/superpowers/specs/2026-12-14-job-discovery-models-design.md`, `CLAUDE.md:9`, `docs/superpowers/specs/2026-12-14-jobler-design.md` (§12)

- [ ] **Step 1: Rename the branch.** It exists only locally.

Run: `git branch -m feat/himalayas-source feat/milestone-1-one-source && git branch --show-current`
Expected: `feat/milestone-1-one-source`

- [ ] **Step 2: Delete the superseded Himalayas spec and plan.**

Run: `git rm -f docs/superpowers/specs/2026-12-14-himalayas-source-design.md docs/superpowers/plans/2026-12-14-himalayas-source.md`

- [ ] **Step 3: Rewrite the roadmap.**
  - "How a step moves" now says each **milestone** gets one spec, one plan and one pull request. Keep the rest of that section's rules.
  - Milestone 1's table becomes one row. Its status is `building`, it links this spec and this plan, and its PR cell lists `#4` (models) plus the milestone PR, added once it opens.
  - Steps 1.1, 1.2 and 1.3 are gone.

- [ ] **Step 4: Point the models spec at the milestone spec.** Its links to the Himalayas spec become links to the milestone spec. The step numbers it cites ("1.1", "1.2", "1.3", "later in 1.1") become "milestone 1".

- [ ] **Step 5: Update `CLAUDE.md` line 9.** It now reads: "Each milestone gets its own spec, plan and pull request; update its row as it moves."

- [ ] **Step 6: Add a paragraph to design §12.**
  - Milestone 1 stores only the `jobs` and `listings` tables.
  - Expired Jobs are deleted, not flagged, as Himalayas' terms require. Replace "expired flag" with that.
  - The other tables arrive with their milestones.

- [ ] **Step 7: Check for dangling links.**

Run: `grep -rn "himalayas-source" docs CLAUDE.md`
Expected: no output.

### Task 2: The adapter depends on a `JsonFetcher` Protocol

**Files:**
- Modify: `src/jobler/contexts/job_discovery/source_adapter.py`, `src/jobler/contexts/job_discovery/sources/himalayas.py`
- Test: `tests/contexts/job_discovery/test_himalayas_adapter.py`

**Interfaces:**
- Produces:
  - `class JsonFetcher(Protocol)` with `async def fetch_json(self, url: str, params: Mapping[str, str | int]) -> object`. Its docstring says it raises `jobler.infrastructure.http_client.HttpFetchError` when the URL can't be fetched and read as JSON.
  - `HimalayasAdapter(json_fetcher: JsonFetcher)`.
- `PacedHttpClient` stays unchanged and satisfies `JsonFetcher` structurally. It imports nothing from `contexts`.

- [ ] **Step 1: Write the failing test.** Add a test proving the adapter works with any fetcher, not only `PacedHttpClient`:

```python
class FetcherReturning:
    """A JsonFetcher that answers every request with one body, with no HTTP at all."""

    def __init__(self, body: object) -> None:
        self.body = body

    async def fetch_json(self, url: str, params: Mapping[str, str | int]) -> object:
        return self.body if params["page"] == 1 else {"jobs": []}


async def test_the_adapter_reads_from_any_json_fetcher() -> None:
    adapter = HimalayasAdapter(FetcherReturning({"jobs": [himalayas_job(guid="https://himalayas.app/j/1")]}))

    listings = await adapter.fetch_listings("python")

    assert [listing.source_job_id for listing in listings] == ["https://himalayas.app/j/1"]
```

- [ ] **Step 2: Run it.**

Run: `uv run pytest tests/contexts/job_discovery/test_himalayas_adapter.py::test_the_adapter_reads_from_any_json_fetcher -v`
Expected: PASS at runtime, because Python doesn't check the annotation. The red is the type check: `uv run ty check src/ tests/contexts/job_discovery/test_himalayas_adapter.py` reports that `FetcherReturning` is not a `PacedHttpClient`.

- [ ] **Step 3: Add `JsonFetcher` to `source_adapter.py`.** Change `HimalayasAdapter.__init__` to take `json_fetcher: JsonFetcher`, and rename the attribute to match.

`himalayas.py` still imports `HttpFetchError` from infrastructure to translate it, which is a downward import and allowed. It drops its import of `PacedHttpClient`.

- [ ] **Step 4: Run the Himalayas tests and the type check.**

Run: `uv run pytest tests/contexts/job_discovery -q && uv run ty check src/ tests/contexts/job_discovery/test_himalayas_adapter.py`
Expected: all pass, with no ty errors.

### Task 3: The HTTP client keeps its pace across concurrent calls and after a 429

**Files:**
- Modify: `src/jobler/infrastructure/http_client.py`
- Test: `tests/infrastructure/test_http_client.py`

**Interfaces:**
- `PacedHttpClient`'s public surface is unchanged.
- **Internal state:** replace "last request started at" with "the earliest moment the next request may start". An `asyncio.Lock` guards it.
- **`_wait_for_turn`:** under the lock, sleep until that moment, then set it to `clock() + gap`.
- **On a 429:** set it to `max(itself, clock() + retry wait)`, then retry through `_wait_for_turn`. A second 429 also pushes it back before raising `HttpFetchError`.

- [ ] **Step 1: Make `FakeTime.sleep` yield to the event loop.** Add `await asyncio.sleep(0)` after advancing `now`. A sleep that never yields hides races. Re-run the file: all 12 existing tests still pass.

- [ ] **Step 2: Write the failing tests.**

```python
async def test_concurrent_requests_are_still_spaced_by_the_gap(
    respx_mock: respx.MockRouter, client: PacedHttpClient, fake_time: FakeTime
) -> None:
    respx_mock.get(URL).respond(json={})

    await asyncio.gather(*(client.fetch_json(URL, {}) for _ in range(3)))

    assert fake_time.waits == [2.0, 2.0]


async def test_a_429_holds_back_the_next_request_even_after_the_fetch_failed(
    respx_mock: respx.MockRouter, client: PacedHttpClient, fake_time: FakeTime
) -> None:
    request_times: list[float] = []

    def record_and_answer(request: httpx.Request) -> httpx.Response:
        request_times.append(fake_time.now)
        is_rate_limited = len(request_times) <= 2
        if is_rate_limited:
            return httpx.Response(429, headers={"Retry-After": "30"})
        return httpx.Response(200, json={})

    respx_mock.get(URL).side_effect = record_and_answer

    with pytest.raises(HttpFetchError):
        await client.fetch_json(URL, {})
    await client.fetch_json(URL, {})

    assert request_times == [0.0, 30.0, 60.0]
```

- [ ] **Step 3: Run them.**

Run: `uv run pytest tests/infrastructure/test_http_client.py -v`
Expected: both new tests FAIL.
- The concurrent test gets `[2.0]` or `[2.0, 0.0]`: the third call slips through while the second sleeps.
- The 429 test gets `[0.0, 30.0, 32.0]`.

- [ ] **Step 4: Implement the lock and the shared next allowed start** as the Interfaces block says.

- [ ] **Step 5: Run the file.**

Run: `uv run pytest tests/infrastructure/test_http_client.py -v`
Expected: 14 passed (the 12 existing and the 2 new).

### Task 4: Listings carry an expiry date

**Files:**
- Modify: `src/jobler/contexts/job_discovery/listing.py`, `job.py`, `sources/himalayas.py`
- Test: `tests/contexts/job_discovery/test_listing.py`, `test_job.py`, `test_himalayas_adapter.py`

**Interfaces:**
- Produces:
  - `Listing.expires_at: datetime | None = field(default=None, compare=False)`, the last field. It is refused when it is set without a timezone, with the message `expires_at must have a timezone`.
  - `Listing.has_expired_by(self, now: datetime) -> bool`: true when `expires_at` is set and is at or before `now`.
  - `Job.has_expired_by(self, now: datetime) -> bool`: true when every Listing has expired by `now`.
- The Himalayas adapter reads `expiryDate` (Unix seconds) into `expires_at` in UTC. A missing key or `null` gives `None`.

- [ ] **Step 1: Write the failing tests.**
  - **`test_listing.py`:**
    - `test_expires_at_defaults_to_none`;
    - `test_an_expiry_date_without_a_timezone_is_refused` (`pytest.raises(ValueError, match="expires_at must have a timezone")`);
    - `test_has_expired_by` parametrized over `expires_at` and its expectation:
      - `None` → `False`;
      - a day after `now` → `False`;
      - equal to `now` → `True`;
      - a day before `now` → `True`.
  - **`test_job.py`:**
    - `test_a_job_has_expired_only_when_every_listing_has` (two Listings, one expired → `False`; both expired → `True`).
  - **`test_himalayas_adapter.py`:**
    - in the field-by-field test, add `expiryDate: 1798761600` → `expires_at == datetime(2027, 1, 1, tzinfo=UTC)`;
    - `test_a_job_without_an_expiry_date_never_expires`, parametrized over a missing key and `None`;
    - add `expiryDate="soon"` to the wrongly typed fields cases (the job is skipped).

- [ ] **Step 2: Run them.**

Run: `uv run pytest tests/contexts/job_discovery -q`
Expected: the new tests FAIL (no `expires_at` attribute, no `has_expired_by`).

- [ ] **Step 3: Implement the field, the rule on `Listing` and `Job`, and the adapter mapping.**
  - Rework the existing timezone refusal so it covers both dates, rather than copying it.
  - In the adapter, use a helper beside `_text` for the optional date. A non-number fails inside `datetime.fromtimestamp` with `TypeError`, which the existing `suppress` already skips.

- [ ] **Step 4: Run them.**

Run: `uv run pytest tests/contexts/job_discovery -q`
Expected: all pass.

### Checkpoint A: review and commit

- [ ] Run the clean-code-reviewer agent on the uncommitted change (Tasks 1–4 plus the draft). Fix what holds up.
- [ ] Stage the Part A files explicitly:
  - `git add docs/ CLAUDE.md pyproject.toml src/ tests/`
  - Never use `-A`: `.gitignore`, `docker-compose.yml` and `.claude/` stay unstaged.
- [ ] Run `make check`. Expected: every hook passes.
- [ ] **Stop. Ask the owner to review the staged diff.** After approval, commit:

```text
feat: fetch Listings from Himalayas through the Source Adapter Protocol
```

---

## Part B — Store

### Task 5: The Job Store Protocol, its contract suite and the in-memory store

**Files:**
- Create: `src/jobler/contexts/job_discovery/job_store.py`, `src/jobler/contexts/job_discovery/in_memory_job_store.py`, `tests/contexts/job_discovery/job_store_contract.py`, `tests/contexts/job_discovery/test_in_memory_job_store.py`

**Interfaces:**
- Consumes: `Listing`, `Job`, `Listing.has_expired_by` and `Job.has_expired_by` from Task 4.
- Produces, in `job_store.py`:
  - `@dataclass(frozen=True) class StoredJob: id: int; job: Job; first_seen_at: datetime; last_seen_at: datetime`.
  - `class JobStore(Protocol)`:
    - `async def save_listings(self, listings: Sequence[Listing], seen_at: datetime) -> tuple[StoredJob, ...]`
    - `async def list_jobs(self, now: datetime) -> tuple[StoredJob, ...]`
    - `async def delete_expired(self, now: datetime, unseen_for: timedelta) -> int`
  - **The unseen rule:** a Job is deleted when `now - last_seen_at > unseen_for`, strictly. A Job last seen exactly `unseen_for` ago is kept.
- Produces, in `in_memory_job_store.py`: `InMemoryJobStore()`. It holds a dict of identity → `StoredJob` and gives out IDs 1, 2, 3 and so on.
- **The contract:** `JobStoreContract` in `job_store_contract.py` is a plain base class whose tests take a `job_store: JobStore` fixture. Each subclassing test module provides that fixture, so the Postgres run can build its store from an async fixture.

- [ ] **Step 1: Write the contract suite and the in-memory run.**
  - `test_in_memory_job_store.py` holds `class TestInMemoryJobStoreMeetsTheContract(JobStoreContract)` and a `job_store` fixture returning `InMemoryJobStore()`.
  - Build Listings with the `make_listing` fixture from the existing `conftest.py`.
  - The contract tests:
    - `test_saving_a_new_listing_creates_a_job_seen_now`: the result's single `StoredJob` has an `int` ID, `job.listings == (listing,)`, and both seen dates equal `seen_at`.
    - `test_saving_a_known_identity_updates_it_and_keeps_its_id_and_first_seen`:
      1. save at `t1`;
      2. save the same identity with `title="Staff Engineer"` at `t2`;
      3. `list_jobs` has one Job, titled "Staff Engineer", with the same ID, `first_seen_at == t1` and `last_seen_at == t2`.
    - `test_save_returns_the_jobs_in_the_listings_order`.
    - `test_list_jobs_puts_the_most_recently_posted_first_and_breaks_ties_by_id`:
      - three Listings: two posted on the same day, one earlier;
      - the expected order is the newest pair first, lower ID first, then the earlier one.
    - `test_list_jobs_leaves_out_expired_jobs`: one Listing with `expires_at` before `now`, and one with `None`.
    - `test_delete_expired_removes_expired_and_long_unseen_jobs_and_counts_them`:
      - with `unseen_for=timedelta(days=30)`, there are four Jobs:
        - one expired;
        - one last seen 31 days ago;
        - one last seen exactly 30 days ago, which is kept;
        - one fresh;
      - the call returns `2`, and two Jobs remain.
    - `test_the_round_trip_keeps_every_listing_field`:
      - use a Listing whose `posted_at` is in `+02:00` and whose `expires_at` is set;
      - compare every field with `dataclasses.astuple` (Listing equality ignores non-identity fields).
    - `test_the_round_trip_keeps_a_missing_expiry_date`.

- [ ] **Step 2: Run them.**

Run: `uv run pytest tests/contexts/job_discovery/test_in_memory_job_store.py -q`
Expected: FAIL at import (no `job_store` module).

- [ ] **Step 3: Implement `job_store.py` and `InMemoryJobStore`.**

- [ ] **Step 4: Run them.**

Run: `uv run pytest tests/contexts/job_discovery/test_in_memory_job_store.py -q`
Expected: 8 passed.

### Task 6: Settings and the database engine

**Files:**
- Create: `src/jobler/settings.py`, `src/jobler/infrastructure/database.py`, `tests/test_settings.py`
- Modify: `pyproject.toml` (import-linter contracts), `.env.example`

**Interfaces:**
- Produces:
  - **`jobler.settings.Settings(BaseSettings)`:**
    - `database_url: str = "postgresql+psycopg://jobler:jobler@localhost:5432/jobler"`;
    - `model_config = SettingsConfigDict(env_prefix="JOBLER_", env_file=".env", extra="ignore")`.
  - **`jobler.infrastructure.database`:**
    - `create_database_engine(database_url: str) -> AsyncEngine`;
    - `create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]`, using SQLModel's `AsyncSession` with `expire_on_commit=False`.

- [ ] **Step 1: Write the failing tests.** Construct `Settings(_env_file=None)` so the real `.env` is never read.
  - `test_the_database_url_defaults_to_the_compose_database`;
  - `test_the_database_url_is_read_from_jobler_database_url`, which uses `monkeypatch.setenv("JOBLER_DATABASE_URL", ...)`.

- [ ] **Step 2: Run them.**

Run: `uv run pytest tests/test_settings.py -q`
Expected: FAIL at import.

- [ ] **Step 3: Implement `settings.py` and `database.py`.**

- [ ] **Step 4: Add the import-linter contracts** after the httpx one, each with a one-line `#` reason, as the httpx contract has:
  - "Only the database modules import SQLModel, SQLAlchemy and psycopg": `sqlmodel`, `sqlalchemy` and `psycopg`, allowed in `jobler.infrastructure.database` and `jobler.contexts.job_discovery.postgres_job_store`.
    - The second module doesn't exist until Task 7. If import-linter refuses a missing allowed importer, add this contract in Task 7.
  - "Only settings imports pydantic-settings": `pydantic_settings`, allowed in `jobler.settings`.
  - The FastAPI contract waits for Task 10, because a contract naming a missing module fails.

- [ ] **Step 5: Add `JOBLER_DATABASE_URL` to `.env.example`.** Put it under a "Jobler" heading with a comment, give it the default value, and remove the line saying JOBLER settings are "added as the code that reads them lands".

- [ ] **Step 6: Run the checks.**

Run: `uv run pytest tests/test_settings.py -q && make imports typecheck`
Expected: 2 passed. Both import-linter contracts are kept, and ty reports no errors.

### Task 7: The Postgres store, the migrations and the test database

**Files:**
- Create:
  - `src/jobler/contexts/job_discovery/postgres_job_store.py`
  - `alembic.ini`
  - `migrations/env.py`, `migrations/script.py.mako`, `migrations/versions/0001_jobs_and_listings.py`
  - `docker/postgres/create-test-database.sql`
  - `tests/contexts/job_discovery/test_postgres_job_store.py`
  - `tests/postgres.py`, a test helper for the database fixture
  - `tests/test_postgres_guard.py`
- Modify: `Makefile` (`migrate`), `.env.example`, `pyproject.toml` (the `postgres` marker text; ruff per-file ignores for `migrations/` only if a rule cannot be met)

**Interfaces:**
- Consumes: `JobStore`, `StoredJob` and `JobStoreContract` (Task 5); `create_database_engine` and `create_session_factory` (Task 6).
- Produces:
  - `PostgresJobStore(session_factory: async_sessionmaker[AsyncSession])`.
  - **The tables:** two SQLModel classes with `table=True`. They are private to the module, apart from the metadata Alembic reads.
    - `jobs`: `id` identity primary key, `first_seen_at`, `last_seen_at`.
    - `listings`: `id`, `job_id` (FK to `jobs.id` with `ondelete="CASCADE"`), `source`, `source_job_id`, `title`, `company`, `location`, `description`, `url`, `posted_at`, `expires_at` (nullable).
    - Unique constraint `uq_listings_source_job` on (`source`, `source_job_id`).
    - Every date column is `DateTime(timezone=True)`.
  - `JOB_STORE_METADATA`, the `MetaData` that `migrations/env.py` imports.
  - `require_test_database(url: str) -> str` in `tests/postgres.py`. It raises `ValueError` unless the URL's database name ends in `_test`.
- **`save_listings` algorithm,** one transaction for the whole call. For each Listing:
  1. Insert a new `jobs` row with both seen dates set to `seen_at`.
  2. Insert the listing with `ON CONFLICT ON CONSTRAINT uq_listings_source_job DO UPDATE SET` every non-identity column, `RETURNING job_id`.
  3. If the returned `job_id` is not the new Job's ID, the identity was already stored, by an earlier save or a concurrent one:
     - delete the new `jobs` row;
     - set the existing Job's `last_seen_at = seen_at`.

  The unique constraint is what makes two concurrent saves agree.
- **`list_jobs` and `delete_expired`:** written in SQL, matching the rules in Task 5. A Job has expired when no Listing has `expires_at IS NULL OR expires_at > now`.
- **`migrations/env.py`:**
  - async, following Alembic's async template;
  - the URL comes from `config.get_main_option("sqlalchemy.url")` when a caller set it, otherwise from `Settings().database_url`;
  - `target_metadata = JOB_STORE_METADATA`.
- **The first migration** is written by hand and creates exactly the two tables above. It does not enable pgvector, which comes in milestone 3.

- [ ] **Step 1: Write the test database guard test** in `tests/test_postgres_guard.py`:

```python
@pytest.mark.parametrize("url", [
    "postgresql+psycopg://jobler:jobler@localhost:5432/jobler",
    "postgresql+psycopg://jobler:jobler@localhost:5432/langfuse",
])
def test_a_database_not_named_for_tests_is_refused(url: str) -> None:
    with pytest.raises(ValueError, match="_test"):
        require_test_database(url)


def test_a_test_database_is_accepted() -> None:
    url = "postgresql+psycopg://jobler:jobler@localhost:5432/jobler_test"
    assert require_test_database(url) == url
```

- [ ] **Step 2: Run it.**

Run: `uv run pytest tests/test_postgres_guard.py -q`
Expected: FAIL at import.

- [ ] **Step 3: Write `tests/postgres.py`** with `require_test_database` and the database fixtures:
  - **A session-scoped fixture:**
    - skips the test when `JOBLER_TEST_DATABASE_URL` is unset;
    - checks the URL with `require_test_database`;
    - runs `alembic upgrade head` against it through `alembic.command.upgrade`, with `sqlalchemy.url` set on the `Config`. If an event loop is already running, run it in a worker thread, because the async `env.py` calls `asyncio.run`.
  - **A function-scoped async fixture:**
    - builds the engine and session factory;
    - empties both tables before each test (`TRUNCATE listings, jobs RESTART IDENTITY CASCADE`);
    - disposes of the engine afterwards.
  - Register the fixtures through `tests/contexts/job_discovery/conftest.py` with `pytest_plugins` or an import, whichever pytest accepts from a non-root conftest. Otherwise, put them in the root `tests/conftest.py`.

- [ ] **Step 4: Write `test_postgres_job_store.py`.** Mark the module with `pytestmark = pytest.mark.postgres`. It holds:
  - `class TestPostgresJobStoreMeetsTheContract(JobStoreContract)` with a `job_store` fixture returning `PostgresJobStore(session_factory)`;
  - `test_two_concurrent_saves_of_a_new_listing_make_one_job`: `asyncio.gather` two `save_listings([same_listing], seen_at)` calls on the same store, then `list_jobs` returns exactly one Job, and both results carry its ID.

- [ ] **Step 5: Create the test database** in a new file, `docker/postgres/create-test-database.sql`. It holds a header comment matching the Langfuse script, then `CREATE DATABASE jobler_test;`. Don't touch `docker-compose.yml`, because the whole directory is already mounted.

- [ ] **Step 6: Run the tests without Postgres.**

Run: `uv run pytest tests/contexts/job_discovery/test_postgres_job_store.py -q`
Expected: every test SKIPPED, because `JOBLER_TEST_DATABASE_URL` is unset.

- [ ] **Step 7: Implement `PostgresJobStore`, the tables, `alembic.ini`, `migrations/` and the first migration.** Add to the Makefile:
  - `migrate: ## Apply the database migrations (needs make up)`, which runs `uv run alembic upgrade head`;
  - `migrate` in `.PHONY`.

- [ ] **Step 8: Run them against a real database.**

Run:
```bash
make up
docker compose exec postgres createdb -U jobler jobler_test   # only needed for a volume made before this change
JOBLER_TEST_DATABASE_URL=postgresql+psycopg://jobler:jobler@localhost:5432/jobler_test uv run pytest -m postgres -q --no-cov
```
Expected: 9 passed (8 contract tests and the concurrency test).

- [ ] **Step 9: Check that the migration creates the schema.**

Run: `make migrate && docker compose exec postgres psql -U jobler -d jobler -c '\d listings'`
Expected: the columns listed above, the unique constraint `uq_listings_source_job` and the FK to `jobs` with `ON DELETE CASCADE`.

- [ ] **Step 10: Add the Jobler test settings to `.env.example`.**
  - `JOBLER_TEST_DATABASE_URL`, with a comment: it is used only by the `postgres` tests, must name a database ending in `_test`, and is created in an existing volume with `docker compose exec postgres createdb -U jobler jobler_test`.
  - Update the `postgres` marker text in `pyproject.toml`: "needs JOBLER_TEST_DATABASE_URL (a *_test database); skipped without it".

### Task 8: The Postgres tests in the one gate

**Files:**
- Modify: `Makefile` (`test`), `.github/workflows/ci.yml`, `pyproject.toml` (`[tool.coverage.run]`), `.secrets.baseline` (only if detect-secrets flags the test password)

- [ ] **Step 1: Run the `postgres` tests from `make test` only when the variable is set.**

```makefile
# The Postgres store tests run only when a test database is given (CI always gives one).
POSTGRES_TESTS := $(if $(JOBLER_TEST_DATABASE_URL),,and not postgres)
```

The pytest call becomes `uv run pytest -m "not ollama $(POSTGRES_TESTS)"`. Update the help text to "skips Ollama tests, and Postgres tests unless JOBLER_TEST_DATABASE_URL is set".

- [ ] **Step 2: Leave out the two modules only Postgres reaches.** In `pyproject.toml`:

```toml
[tool.coverage.run]
# Only the postgres tests reach these, and the 80% gate is measured without them (milestone 1 spec).
omit = ["src/jobler/contexts/job_discovery/postgres_job_store.py", "src/jobler/infrastructure/database.py"]
```

- [ ] **Step 3: Add a Postgres service container to the CI job.**
  - Image `docker.io/pgvector/pgvector:1.0.0-pg18`, the same one as Compose.
  - `POSTGRES_USER: jobler`, `POSTGRES_PASSWORD: jobler`, `POSTGRES_DB: jobler_test`.
  - Port `5432:5432`, with a `pg_isready` health check.
  - The job sets `env: JOBLER_TEST_DATABASE_URL: postgresql+psycopg://jobler:jobler@localhost:5432/jobler_test`.
  - There is no new step: `make check` runs the pre-push test hook, which now includes the `postgres` tests.

- [ ] **Step 4: Run the gate both ways.**

Run: `make test`
Expected: the `postgres` tests are deselected, and coverage is at least 80%.

Run: `JOBLER_TEST_DATABASE_URL=postgresql+psycopg://jobler:jobler@localhost:5432/jobler_test make test`
Expected: the `postgres` tests run and pass.

Then `git add` everything and run `make check`.
Expected: actionlint, zizmor and detect-secrets pass. If detect-secrets flags `jobler:jobler`, audit it into `.secrets.baseline` with `uv run detect-secrets scan --baseline .secrets.baseline`. It is a local-only dev password and already Compose's default.

### Checkpoint B: review and commit

- [ ] Run the clean-code-reviewer agent on the uncommitted change. Fix what holds up.
- [ ] Stage the Part B files explicitly, never `docker-compose.yml` or `.gitignore`, then run `make check`.
- [ ] **Stop. Ask the owner to review.** After approval, commit:

```text
feat: store Jobs in Postgres behind the Job Store Protocol
```

---

## Part C — Search

### Task 9: The Search workflow

**Files:**
- Create: `src/jobler/workflows/__init__.py`, `src/jobler/workflows/search.py`, `tests/workflows/test_search.py`

**Interfaces:**
- Consumes: `SourceAdapter` and `SourceFetchError` (Part A); `JobStore`, `StoredJob` and `InMemoryJobStore` (Task 5); `Listing.has_expired_by` (Task 4).
- Produces, in `workflows/search.py`:
  - `type Clock = Callable[[], datetime]`, which returns an aware UTC datetime;
  - `UNSEEN_JOB_RETENTION = timedelta(days=30)`, with a comment citing design §16;
  - `@dataclass(frozen=True) class SearchResult: jobs: tuple[StoredJob, ...]; failed_sources: tuple[str, ...]`;
  - `async def run_search(keywords: str, source_adapters: Sequence[SourceAdapter], job_store: JobStore, clock: Clock, retention: timedelta) -> SearchResult`.
- **The flow,** as in the spec:
  1. `now = clock()`.
  2. `delete_expired(now, retention)`.
  3. Fetch from every adapter concurrently. Only `SourceFetchError` is caught; it records `adapter.terms.source` as failed and never cancels the others. Any other exception is a bug and propagates.
  4. Drop the Listings that have expired by `now`.
  5. Save the rest with `seen_at=now`, in Source order.

- [ ] **Step 1: Write the failing tests.**
  - **Fakes:**
    - `FakeAdapter(source, listings)`, and a `FailingAdapter(source)` that raises `SourceFetchError`;
    - a fixed `clock` returning `datetime(2026, 12, 14, 10, tzinfo=UTC)`;
    - `InMemoryJobStore`.
  - **The tests:**
    - `test_jobs_come_back_in_each_sources_order_sources_in_the_order_given`;
    - `test_a_failing_source_is_reported_and_the_others_jobs_still_come_back`;
    - `test_when_every_source_fails_there_are_no_jobs_and_all_are_reported`;
    - `test_a_second_search_updates_last_seen_without_duplicating`, which advances the clock between the runs;
    - `test_expired_and_long_unseen_jobs_are_deleted_before_the_fetch`, which seeds the store directly and checks that `list_jobs` keeps only what remains;
    - `test_a_fetched_listing_that_has_already_expired_is_not_stored` (Review Focus 2).

- [ ] **Step 2: Run them.**

Run: `uv run pytest tests/workflows -q`
Expected: FAIL at import.

- [ ] **Step 3: Implement `run_search`.** Either `asyncio.gather` with a per-adapter wrapper or a `TaskGroup` with a wrapper works, as long as a failure is caught inside the wrapper so that no sibling is cancelled.

- [ ] **Step 4: Run the tests and the import contracts.**

Run: `uv run pytest tests/workflows -q && make imports`
Expected: 6 passed, and the layers contract is kept (`workflows` imports only `contexts`).

No checkpoint here: Part C goes straight on to Part D on the same branch, and both are reviewed together at Checkpoint D.

---

## Part D — API

### Task 10: The endpoints, with Protocol-typed dependencies

**Files:**
- Create:
  - `src/jobler/interfaces/__init__.py`, `src/jobler/interfaces/api/__init__.py`
  - `src/jobler/interfaces/api/schemas.py`, `dependencies.py`, `routes.py`
  - `tests/interfaces/api/test_routes.py`
- Modify: `pyproject.toml` (the FastAPI contract)

**Interfaces:**
- Consumes: `run_search`, `SearchResult`, `Clock` and `UNSEEN_JOB_RETENTION` (Task 9); `JobStore`, `StoredJob` and `InMemoryJobStore`; `SourceAdapter`.
- Produces:
  - **`schemas.py`** (pydantic):
    - `SearchRequest(keywords: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)])`;
    - `AttributionResponse(source: str, url: str)`;
    - `JobResponse(id, title, company, location, description, posted_at, first_seen_at, last_seen_at, attributions: list[AttributionResponse])`, with `JobResponse.from_stored_job(stored_job: StoredJob) -> JobResponse`;
    - `SearchResponse(jobs: list[JobResponse], failed_sources: list[str])`;
    - `JobListResponse(jobs: list[JobResponse])`.
  - **`dependencies.py`:**
    - `get_source_adapters(request: Request) -> Sequence[SourceAdapter]` and `get_job_store(request: Request) -> JobStore`, both reading `request.app.state`;
    - `get_clock() -> Clock`, which returns a function giving `datetime.now(UTC)`.
  - **`routes.py`:** `router = APIRouter()`, with
    - `POST /searches -> SearchResponse`, which calls `run_search(..., retention=UNSEEN_JOB_RETENTION)`;
    - `GET /jobs -> JobListResponse`, which calls `job_store.list_jobs(clock())`.
  - The handlers only parse, call and shape.
  - Timestamps serialize as ISO 8601 in UTC with a `Z` suffix, as in the spec's example. Check pydantic's output, and add a serializer only if it prints `+00:00`.
- **The test app:**
  - a `FastAPI()` that includes `router`;
  - `dependency_overrides` for the three dependencies (fake adapters, `InMemoryJobStore`, a fixed clock);
  - `TestClient(app)`, not used as a context manager, so no lifespan runs.

- [ ] **Step 1: Write the failing tests.**
  - `test_a_search_returns_the_jobs_with_their_attributions`: asserts the full JSON for one Job, equal to the spec's example shape, with `attributions == [{"source": "himalayas", "url": ...}]` and `failed_sources == []`.
  - `test_a_failed_source_is_named_in_failed_sources`.
  - `test_keywords_are_trimmed_before_the_search`: a recording fake adapter receives `"python developer"` for `"  python developer  "`.
  - `test_blank_or_too_long_keywords_are_refused`, parametrized over `""`, `"   "` and `"x" * 201`, expecting 422.
  - `test_list_jobs_returns_every_stored_job`, after seeding the in-memory store.
  - `test_a_store_failure_gives_a_plain_500` (Review Focus 5):
    - a store whose `save_listings` raises `OSError`;
    - `TestClient(app, raise_server_exceptions=False)`;
    - expect status 500 and a response body without `Traceback`.

- [ ] **Step 2: Run them.**

Run: `uv run pytest tests/interfaces -q`
Expected: FAIL at import.

- [ ] **Step 3: Implement the schemas, the dependencies and the routes.** Add the contract "Only the API package imports FastAPI": `fastapi` and `starlette`, allowed in `jobler.interfaces.api` and its modules.

- [ ] **Step 4: Run the tests and the checks.**

Run: `uv run pytest tests/interfaces -q && make imports typecheck`
Expected: 8 passed (six tests, one of them parametrized three ways), the contracts are kept, and ty reports no errors.

### Task 11: The composition root and `make api`

**Files:**
- Create: `src/jobler/interfaces/api/app.py`, `tests/interfaces/api/test_app.py`
- Modify: `Makefile` (`api`)

**Interfaces:**
- Consumes: everything above.
- Produces: `create_app() -> FastAPI`. It includes `router` and has a lifespan that:
  1. builds `Settings()`;
  2. builds the engine and session factory;
  3. builds `PacedHttpClient(HIMALAYAS_TERMS.max_requests_per_minute)`, one per Source and per process;
  4. builds `HimalayasAdapter(that_client)` and `PostgresJobStore(session_factory)`;
  5. puts `source_adapters` and `job_store` on `app.state`;
  6. disposes of the engine on shutdown.

  This is the only module that names concrete classes.

- [ ] **Step 1: Write the failing test.**
  - `test_create_app_serves_the_search_and_jobs_routes`: the app's route paths include `/searches` and `/jobs`.
  - It must not run the lifespan, which would read settings and connect to Postgres.

- [ ] **Step 2: Run it.**

Run: `uv run pytest tests/interfaces/api/test_app.py -q`
Expected: FAIL at import.

- [ ] **Step 3: Implement `create_app`.** Add the Makefile target:
  - `api: ## Serve the API on http://localhost:8000 with auto-reload (needs make up and make migrate)`;
  - it runs `uv run uvicorn jobler.interfaces.api.app:create_app --factory --reload --host 127.0.0.1 --port 8000`;
  - add `api` to `.PHONY`.

- [ ] **Step 4: Run it.**

Run: `uv run pytest tests/interfaces -q`
Expected: all pass.

- [ ] **Step 5: Run the spec's "done when" by hand.**

Run, in another terminal, `make up && make migrate && make api`, then:
```bash
curl -s -X POST localhost:8000/searches -H 'content-type: application/json' -d '{"keywords": "python developer"}' | head -c 600
curl -s localhost:8000/jobs | head -c 300
```
Expected:
- the first returns real Himalayas Jobs, each with an `attributions` link to `himalayas.app`, and `"failed_sources": []`;
- the second lists the same Jobs.

Record the output for the PR's Evidence section.

### Checkpoint D: review, commit and the pull request

- [ ] Run the clean-code-reviewer agent on the uncommitted change. Fix what holds up, then run `make check`.
- [ ] **Stop. Ask the owner to review.** After approval, commit Parts C and D together:

```text
feat: run Searches across the Sources and serve them over the API
```
- [ ] Only when the owner asks:
  1. push the branch;
  2. open the PR with the `pr` skill's template, including the curl output as Evidence and ending with "🤖 Generated with [Claude Code](https://claude.com/claude-code)";
  3. add the PR link to the roadmap row, in a follow-up commit on the branch.
- [ ] After CI passes and the owner merges: switch to `main`, pull, and delete the branch locally and on the remote.
