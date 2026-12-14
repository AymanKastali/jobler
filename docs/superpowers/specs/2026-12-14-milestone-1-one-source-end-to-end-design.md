# Milestone 1 — One Source, end to end

Date: 2026-12-14
Status: Draft for approval
Roadmap: [milestone 1](../../roadmap.md)
Builds on: [the Listing and Job models](2026-12-14-job-discovery-models-design.md), merged in [#4](https://github.com/AymanKastali/jobler/pull/4)
Replaces: the Himalayas source spec and plan, which covered only the fetch. They are deleted in this change, and the links to them point here instead (my call).

## Intent and the why

Milestone 1 makes one Search work end to end. The Candidate asks the API to search for some keywords. Jobler fetches matching jobs from Himalayas, stores them in Postgres as Jobs, and returns them. A second request lists every Job stored so far.

There is no LLM yet. The point of this slice is to prove, on a small path, the architecture rules every later milestone depends on:

- layers that only import downward;
- each outside library behind one wrapper module;
- every collaborator that may vary behind a `Protocol`, with a contract test suite that each implementation runs;
- Source Terms that the code honours, not just records.

A reviewer should be able to read this milestone and predict how milestone 5's extra Sources, milestone 3's ranking and milestone 6's tracking will plug in.

**Protocols for flexibility (owner, 2026-12-14).** Wherever a collaborator may be swapped, the code depends on a `Protocol`, never on a concrete class: other Sources, an in-memory store for tests, another HTTP client. Concrete classes are wired together only in one place, the API's composition root.

## What already exists

- **Merged:** `Listing` and `Job` (`contexts/job_discovery/`), frozen dataclasses with identity rules (design in the models spec).
- **Written, uncommitted:** a draft of part A below:
  - the paced HTTP client;
  - the Source Adapter Protocol with its contract suite;
  - Source Terms and `SourceFetchError`;
  - the Himalayas adapter.

  This milestone keeps that code and changes it where part A says so: the HTTP client goes behind a Protocol, gains a lock, and Listings carry an expiry date.

## Goals

The milestone has four parts, built in this order. Each part ends green and is one or more commits on the milestone's branch.

- **A. Fetch.** Fetch Listings from Himalayas through the Source Adapter Protocol.
- **B. Store.** A Job Store Protocol, an in-memory store and a Postgres store that both pass one contract suite, Alembic migrations, and the database settings.
- **C. Search.** The Search workflow fetches from every Source it is given, stores the Listings as Jobs, removes expired Jobs, and reports which Sources failed.
- **D. API.** A FastAPI app with `POST /searches` and `GET /jobs`, wired in one composition root, plus `make api` and `make migrate`.

**Done when:**
- `make up && make migrate && make api` runs locally.
- `curl -X POST localhost:8000/searches -d '{"keywords": "python developer"}'` returns real Himalayas Jobs, each with its Attribution link.
- `GET /jobs` lists them.
- `make check` passes locally and in CI, including the Postgres store tests.

## Non-goals

| Left out | Arrives with |
|---|---|
| Any LLM, Query Plans, Broadening, resumable Searches, streaming results (SSE) | The search graph (milestone 4) |
| Embeddings, the pgvector column, the full-text index | Ranking (milestone 3). The pgvector extension is created by milestone 3's first migration, not now. |
| Storing Searches (their Filters, the queries tried) | The search graph (milestone 4), the first reader |
| Filters, Country Scope, search parameters other than keywords | Milestone 3 |
| More Sources, Deduplication, the Injection Scan | Milestone 5 |
| The response cache and the source fetch log | Milestone 4, when Broadening repeats fetches |
| The apply link (`applicationLink`), a job details endpoint | The job details page. Himalayas requires every Apply action to use it. |
| HTML-to-text conversion of descriptions | The first reader (embedding, milestone 3) |
| An API service in Docker Compose | The UI milestone (8). Until then the API runs with `make api`. |
| A Himalayas API key | The first time the unkeyed limit is hit |
| Authentication | Never in v1: one Candidate per installation, every port on 127.0.0.1 |

## Anti-goals

- **A Source's schema outside its adapter.** Nothing outside `sources/himalayas.py` sees `guid`, `companyName` or Unix timestamps.
- **A concrete collaborator where a Protocol fits.** The workflow, the adapter and the API handlers name Protocols. Only the composition root names concrete classes.
- **An outside library outside its wrapper.** httpx only in the HTTP client; SQLModel, SQLAlchemy and psycopg only in the database modules; FastAPI only in the API package; pydantic-settings only in settings.
- **Business logic in the API.** A handler parses the request, calls the workflow or the store, and shapes the response.
- **A unit test that needs the network or Postgres.** Unit tests use respx and the in-memory store. The Postgres store tests are marked `postgres`.
- **Keeping Jobs past their Source's terms.** Expired Jobs are deleted, as Himalayas requires.

## Where the code sits

The import-linter layers let a module import only from the layers below it: interfaces → workflows → contexts → infrastructure → settings.

```text
src/jobler/
├── settings.py                       # Settings (pydantic-settings): the database URL
├── infrastructure/
│   ├── http_client.py                # PacedHttpClient, HttpFetchError — the only httpx importer
│   └── database.py                   # async engine and session factory from the database URL
├── contexts/job_discovery/
│   ├── listing.py, job.py            # merged
│   ├── source_adapter.py             # SourceAdapter, JsonFetcher, SourceTerms, SourceFetchError
│   ├── sources/himalayas.py          # HimalayasAdapter, HIMALAYAS_TERMS
│   ├── job_store.py                  # JobStore Protocol, StoredJob
│   ├── in_memory_job_store.py        # InMemoryJobStore
│   └── postgres_job_store.py         # PostgresJobStore and its tables
├── workflows/
│   └── search.py                     # run_search, SearchResult
└── interfaces/api/
    ├── app.py                        # the FastAPI app and its lifespan (composition root)
    └── schemas.py                    # request and response models
migrations/                           # Alembic, at the repo root
```

**Why the Postgres store sits in the context, not in `infrastructure`.** It translates between Jobs and rows, and `infrastructure` cannot import `Job`. This is the same reason the Himalayas adapter sits there. `infrastructure/database.py` holds only what is generic: building the engine and sessions from a URL.

**New import-linter contracts:**
- only the database modules import SQLModel, SQLAlchemy and psycopg;
- only `interfaces.api` imports FastAPI;
- only `settings` imports pydantic-settings.

The httpx contract already exists.

## A. Fetch

The draft code stays. The behaviour below is what it must meet, including three changes.

### The Source Adapter Protocol

- `terms`: the adapter's Source Terms.
- `async fetch_listings(keywords) -> tuple[Listing, ...]`. It returns the Listings the Source reports for the keywords, in the Source's order, with no two Listings sharing an identity.
- **Failures:**
  - A Source that can't be reached, or answers with something that isn't a page of jobs, raises `SourceFetchError` naming the Source. The adapter never returns a partial list.
  - One job that can't become a valid Listing (a missing or wrongly typed field, a blank title) is skipped, and the rest of the fetch goes on.

### Source Terms

| Field | Meaning | Himalayas |
|---|---|---|
| `source` | The Source's name, as used in every Listing it reports | `himalayas` |
| `max_requests_per_minute` | The pace the HTTP client keeps for this Source | 30 |

Himalayas allows 60 requests a minute with a key and an unstated lower rate without one. The adapter keeps half the keyed rate and honours `Retry-After`.

Attribution needs no field: every Listing's `url` is its Attribution link. Retention is read by the Search (part C).

### Change 1: the adapter depends on a `JsonFetcher` Protocol

- **The Protocol:** `JsonFetcher`, defined in `source_adapter.py`, with one method, `async fetch_json(url, params) -> object`.
- **The adapter** takes any `JsonFetcher`.
- **`PacedHttpClient`** satisfies it structurally and imports nothing from the context.
- **Errors:** `HttpFetchError` stays in `infrastructure` (the layer below may not import the layer above), and the Protocol documents that `fetch_json` raises it.
- **Why:** a later Source with an XML feed, or a test, can hand the adapter a different fetcher.

### Change 2: the HTTP client keeps its pace under concurrent calls

- **Why it matters now:** two API requests can search at the same time and share one client per Source.
- **Fix:** the client holds an `asyncio.Lock` around "wait for my turn, then mark my start", so two concurrent calls are still spaced by the gap.
- **Test:** two calls started together, with a fake clock, are spaced by the gap.

### Change 3: Listings carry an expiry date

- `Listing` gains `expires_at: datetime | None` (timezone-aware when set, compared like the other non-identity fields).
- The Himalayas adapter fills it from `expiryDate` (Unix seconds, UTC). A job without one gets `None`.
- The Search uses it to delete expired Jobs (part C).

### The HTTP client

- **Job:** fetch a URL with query parameters and return the parsed JSON.
- **Pacing:** at least `60 / max_requests_per_minute` seconds between its own requests.
- **On a 429:** wait `Retry-After` seconds, capped at 60, and retry once. A missing value, or one given as an HTTP date, waits 60.
- **A 429 holds back every caller (my call).** The wait pushes back the client's next allowed request, so no other call on the same client reaches the Source before `Retry-After` has passed. This includes a second 429 that ends the fetch with an error.
- **Failures:** any other non-2xx status, a transport error, a 10-second timeout or a non-JSON body raises `HttpFetchError`.
- **Tests never really wait:** the sleep and the clock are injected.

### The Himalayas adapter

**Endpoint:** `GET https://himalayas.app/jobs/api/search?q=<keywords>&page=<n>`, with no key and no `sort` (Himalayas' relevance order). Up to 20 jobs per page.

**Paging:** request pages 1, 2, 3 and so on. Stop at the first empty page or after 5 pages (100 jobs). A short page does not mean the last page (Himalayas' docs). A job seen on an earlier page is dropped.

**Translation** (job object checked against a real response, 2026-12-14):

| Listing field | From | Note |
|---|---|---|
| `source` | — | `himalayas` |
| `source_job_id` | `guid` | Himalayas' unique ID, which is the job's page URL |
| `title` | `title` | |
| `company` | `companyName` | |
| `location` | `locationRestrictions` | Empty, `null` or missing: `Remote, worldwide`. Otherwise `Remote: ` plus the countries joined by `, `. |
| `description` | `description` | HTML, as given |
| `url` | `guid` | The job's page at Himalayas, which is also the Attribution link |
| `posted_at` | `pubDate` | Unix seconds to UTC. Himalayas means "last updated" by it; it is the closest date they give. |
| `expires_at` | `expiryDate` | Unix seconds to UTC, or `None` |

A text field that isn't a string, or `locationRestrictions` that isn't a list, makes the job malformed, so it is skipped. A body that isn't an object with a `jobs` list raises `SourceFetchError`.

## B. Store

### The Job Store Protocol

Defined in `job_store.py`. Every method is async.

| Method | Does |
|---|---|
| `save_listings(listings, seen_at) -> tuple[StoredJob, ...]` | For each Listing:<br>• **New identity:** create a Job holding it, with first and last seen set to `seen_at`.<br>• **Known identity:** update the stored Listing's fields in place (the Source may have edited them) and set its Job's last seen to `seen_at`.<br>Returns the Jobs for the given Listings, in the Listings' order. |
| `list_jobs(now) -> tuple[StoredJob, ...]` | Every stored Job that has not expired by `now`, most recently posted first, ties broken by ID. |
| `delete_expired(now, unseen_for) -> int` | Deletes every Job whose Listings have all expired (`expires_at` at or before `now`), or that has not been seen for `unseen_for`. Returns how many it deleted. |

- **`StoredJob`:** a frozen dataclass with `id: int`, `job: Job`, `first_seen_at` and `last_seen_at`. The models spec left storage IDs to the store, and this is that. The domain `Job` stays ID-free.
- **Expired (my call):** a Job has expired by `now` when every one of its Listings has an `expires_at` at or before `now`. A Listing with no `expires_at` never expires. `Listing.has_expired_by(now)` and `Job.has_expired_by(now)` state the rule once, so both stores share it. `list_jobs` hides expired Jobs, so `GET /jobs` never shows one between Searches, even before `delete_expired` removes it.
- **A Job deleted and found again** (unseen for 30 days, then fetched again) comes back as a new Job with a new ID and first seen date (my call). Nothing refers to Job IDs until Applications (milestone 6).
- **Until Deduplication** every Job holds exactly one Listing, so "a Listing's Job" is well defined. The tables already allow more, as the models spec requires.

### The contract suite

Written once and run by both stores, like the Source Adapter suite. The two stores must agree on:
- saving a new Listing creates a Job with an ID and both seen dates;
- saving the same identity again updates its fields and its last seen, keeps its ID and first seen, and doesn't add a Job;
- `list_jobs` order, and that it leaves out expired Jobs;
- `delete_expired` deletes expired Jobs and Jobs unseen for too long, keeps the rest, and returns the count;
- the round trip keeps every Listing field exactly, including timezone-aware dates and `expires_at=None`.

### The in-memory store

`InMemoryJobStore`: a dict-backed implementation. It is used by the workflow and API unit tests, and runs the contract suite as a unit test.

### The Postgres store

- **Stack:** SQLModel on async SQLAlchemy 2 with psycopg 3 (`postgresql+psycopg://`). Async, because the API and the HTTP client are.
- **Tables** (in milestone 1, only these columns):
  - `jobs`: `id` (identity), `first_seen_at`, `last_seen_at`.
  - `listings`: `id`, `job_id` (FK to `jobs`, on delete cascade), `source`, `source_job_id`, `title`, `company`, `location`, `description`, `url`, `posted_at`, `expires_at` (nullable). Unique on (`source`, `source_job_id`). Every date column is `timestamptz`.
- **Saving** is one transaction per call. A Listing whose identity exists is updated, not duplicated, even when two Searches save it at the same time. The unique constraint is the guard, and the save uses an upsert.
- **Translation:** the store turns rows into Listings, Jobs and `StoredJob`s. Nothing outside it sees a row type.

### Migrations

- **Alembic**, in `migrations/` at the repo root, with an async `env.py` that takes its URL from the settings and its metadata from the store's tables.
- **First migration:** the two tables above.
- **`make migrate`** runs `alembic upgrade head`. The API doesn't migrate on start-up, so a schema change is always a step the Candidate can see.

### Settings

- **`jobler.settings.Settings`** (pydantic-settings): `database_url`, read from `JOBLER_DATABASE_URL`.
- **Default:** `postgresql+psycopg://jobler:jobler@localhost:5432/jobler`, which matches Compose.
- **`.env.example`** gains the variable with a comment.
- **Tests never construct the real Settings from `.env`.**

### Postgres tests in CI

- **Marking and skipping:** the Postgres store's run of the contract suite is marked `postgres`. It runs against `JOBLER_TEST_DATABASE_URL` and is skipped when that variable is unset, so `make test` still works without Docker.
- **A separate test database (my call):** the tests empty the tables, so they never run against the Candidate's `jobler` database.
  - A new init script in `docker/postgres/` creates `jobler_test` next to `langfuse`.
  - Init scripts only run when the volume is first created, so `.env.example` gives the one command that creates it in an existing volume.
  - The fixture refuses a URL whose database name does not end in `_test`.
- **Isolation:** each test starts from empty tables. The test fixture applies the migrations once per session.
- **CI:** `ci.yml` gets a pgvector Postgres service container and sets `JOBLER_TEST_DATABASE_URL`. The test hook then runs the `postgres` tests too: when the variable is set, the test command no longer excludes them.
- **Rule kept:** it's still one gate. There's no separate CI step, which keeps the "a new check is a hook" rule.

## C. Search

`workflows/search.py`:

```text
run_search(keywords, source_adapters, job_store, clock, retention) -> SearchResult
  now = clock()
  job_store.delete_expired(now, retention)
  fetch from every adapter concurrently; an adapter that raises SourceFetchError is recorded as failed
  stored = job_store.save_listings(every fetched Listing not expired by now, seen_at=now)
  return SearchResult(jobs=stored, failed_sources=names of the failed Sources)
```

- **Dependencies:** `source_adapters` is a sequence of `SourceAdapter`, `job_store` is a `JobStore` and `clock` is a callable returning an aware UTC datetime. All three are Protocols or callables, so the workflow never names a concrete class.
- **Order of results:** the Jobs come back in each Source's order, Sources in the order given. A Listing repeated across Sources can't happen until Deduplication (identities include the Source).
- **Failures:**
  - A failed Source never fails the Search. It is reported in `failed_sources`, so the API can show a visible notice (design §5: a Source problem is a notice, never an error).
  - If every Source fails, the result has no Jobs and lists them all.
- **Retention:** 30 days unseen (design §16), passed in by the composition root as a constant.
  - Expired Jobs and Jobs unseen for 30 days are deleted at the start of each Search, which is when Jobler next touches Source data.
  - No Job is tracked yet (Applications are milestone 6), so all are untracked. Milestone 6 then exempts tracked Jobs.

## D. API

`interfaces/api/`, FastAPI.

### Endpoints

| Endpoint | Request | Response |
|---|---|---|
| `POST /searches` | `{"keywords": "python developer"}`. Keywords trimmed, 1 to 200 characters, otherwise 422. | `200 {"jobs": [Job…], "failed_sources": ["himalayas"]}` |
| `GET /jobs` | — | `200 {"jobs": [Job…]}` |

A Job in a response:

```json
{
  "id": 17,
  "title": "Backend Engineer",
  "company": "Acme",
  "location": "Remote: Canada, United Kingdom",
  "description": "<p>…</p>",
  "posted_at": "2026-12-01T00:00:00Z",
  "first_seen_at": "2026-12-14T10:00:00Z",
  "last_seen_at": "2026-12-14T10:00:00Z",
  "attributions": [{"source": "himalayas", "url": "https://himalayas.app/companies/acme/jobs/backend-engineer"}]
}
```

`attributions` is never empty, because Himalayas' terms require a visible link to every Job.

### The composition root

- **The app's lifespan** builds the concrete objects once per process:
  - the settings;
  - the database engine;
  - one `PacedHttpClient` per Source, from its Source Terms (one client, so the pace holds across requests);
  - the `HimalayasAdapter`;
  - the `PostgresJobStore`.
- **Handlers** receive the adapters, the store and the clock through FastAPI dependencies typed as the Protocols.
- **Tests** override those dependencies with the in-memory store, a fake adapter and a fixed clock. The API tests then cover parsing, validation, the response shape and the failed-Source notice without Postgres or the network.
- **When the database is down,** an unexpected store error gives a 500 with a plain message; FastAPI's default is enough.

### Make targets

- `make api` runs the app with auto-reload on `localhost:8000`.
- `make migrate` applies the migrations.

## Tests

- **Contract suites:** Source Adapter (run by Himalayas) and Job Store (run by the in-memory store as a unit test, and by Postgres marked `postgres`).
- **HTTP client:** pacing, concurrent pacing, the 429 retry and its cap, failures.
- **Himalayas:** the translation table field by field (including `expires_at`), both location forms, paging (empty page, 5-page cap, a short page does not stop), a repeated job, malformed jobs skipped, bodies without a jobs list.
- **Search workflow** (in-memory store, fake adapters, fixed clock):
  - Jobs from two adapters, in order;
  - a failing adapter is reported and the others' Jobs still come back;
  - all adapters failing;
  - a re-run updates last seen without duplicating;
  - expired and long-unseen Jobs are deleted before the fetch.
- **API:** both endpoints, keyword validation (blank, too long), the response shape with attributions, and `failed_sources`.
- **Coverage:** stays at or above 80%, measured without the `postgres` tests. `postgres_job_store.py` and `infrastructure/database.py` are left out of the measure (my call), because a run without Postgres cannot reach them. Their tests are the Postgres contract run.

## Constraints

- Everything in the [models spec's constraints](2026-12-14-job-discovery-models-design.md#constraints) still holds:
  - Python 3.14;
  - names from `CONTEXT.md`;
  - a clean-code review of the whole change before each commit.
- **Dependencies:** all are already in `pyproject.toml` (alembic, fastapi, httpx, psycopg, pydantic-settings, sqlmodel; respx and pytest-asyncio for tests). The milestone adds none, except a test HTTP client if FastAPI's needs one.
- **Domain terms:** `CONTEXT.md` already has Search, Job, Listing, Source Terms and Attribution. A new domain term goes there first. `StoredJob` and `JsonFetcher` are technical, not domain, terms.
- **Docs updated in the same change:**
  - the roadmap (milestone 1 becomes one row with this spec, its plan and its PR);
  - the CLAUDE.md line that says each step gets its own spec (now each milestone);
  - the design doc's §12 (the jobs and listings tables in milestone 1, the rest later).
- **One branch and one pull request for the milestone**, with several commits, reviewed before each commit. The work continues on the current branch, renamed `feat/milestone-1-one-source` (my call; it was never pushed).

## Left to the builder

- **Names:** method, fixture and helper names, within the terms above.
- **Package layout below the files listed:** e.g. whether the API schemas and handlers share a module.
- **The concurrent fetch:** whether it uses `asyncio.gather` or a `TaskGroup`, as long as one failing Source doesn't cancel the others.
- **Library details,** checked against current docs:
  - the exact SQLModel/SQLAlchemy upsert API;
  - the Alembic async template;
  - FastAPI's lifespan and dependency-override APIs;
  - how import-linter names several allowed importers.
- **How the Postgres test fixture empties tables** between tests.
