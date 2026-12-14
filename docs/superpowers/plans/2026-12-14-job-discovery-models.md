# Job Discovery Models Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the `Listing` and `Job` domain types of the Job Discovery context, with their unit tests.

**Architecture:** Two immutable stdlib dataclasses in `src/jobler/contexts/job_discovery/`, in the `contexts` layer of the import-linter contracts. A `Listing` is identified by its Source and the Source's job ID; a `Job` holds one or more Listings and shows its first Listing's details.

**Tech Stack:** Python 3.14 stdlib (`dataclasses`, `datetime`), pytest.

**Spec:** [`docs/superpowers/specs/2026-12-14-job-discovery-models-design.md`](../specs/2026-12-14-job-discovery-models-design.md)

## Global Constraints

- Python 3.14 syntax only; no `from __future__ import annotations`.
- The models import nothing from outside libraries and nothing from Jobler's other layers.
- Names come from `CONTEXT.md` (Listing, Job, Source, Attribution).
- Load the `clean-code` skill before writing `src/`. Before each commit: run the `clean-code-reviewer` agent on the uncommitted change, fix what holds up, then run `make check`.
- ruff runs every rule on the tests too, apart from the ignores in `pyproject.toml`: the test snippets below omit type annotations for brevity, the real tests carry them (`-> None`, and the fixture typed as `Callable[..., Listing]`).
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A whitespace-only `source`, `source_job_id`, `title` or `url` is refused like an empty one (a Source that sends `"  "` has sent nothing).
2. A `posted_at` with a non-UTC offset (e.g. `+04:00`) is accepted: it names a real instant.
3. Two Listings with the same Source and job ID but a different description are equal and hash the same, so a set keeps one.
4. The same job ID from two different Sources gives two different Listings.
5. A Job with several Listings shows the first one's details but gives the Attribution of every Listing, in order.

Each is pinned by a test in the task that owns the code.

---

### Before you start

Work on a fresh branch from `main`: `git switch main && git pull && git switch -c feat/job-discovery-models`. The first commit carries the docs for this step: `docs/roadmap.md`, `CLAUDE.md`, the spec and this plan (`git commit -m "docs: add the roadmap and the spec and plan for step 1.1"`). Leave every other uncommitted file out.

### Task 1: Listing

**Files:**
- Create: `src/jobler/contexts/__init__.py` (one-line docstring), `src/jobler/contexts/job_discovery/__init__.py` (one-line docstring)
- Create: `src/jobler/contexts/job_discovery/listing.py`
- Create: `tests/contexts/job_discovery/conftest.py`
- Test: `tests/contexts/job_discovery/test_listing.py`
- Delete: `tests/.gitkeep`

**Interfaces:**
- Produces:
  - `Listing(source: str, source_job_id: str, title: str, company: str, location: str, description: str, url: str, posted_at: datetime)`, a `@dataclass(frozen=True)`. Equality and hash use only `source` and `source_job_id` (`field(compare=False)` on the other fields). `__post_init__` raises `ValueError` naming the field when `source`, `source_job_id`, `title` or `url` is blank (empty or whitespace only), or when `posted_at` has no timezone.
  - Test fixture `make_listing` in `conftest.py`: returns a function `(**overrides) -> Listing` with valid defaults (`source="himalayas"`, `source_job_id="job-1"`, `title="Backend Engineer"`, `company="Acme"`, `location="Remote"`, `description="Build APIs."`, `url="https://himalayas.app/jobs/job-1"`, `posted_at=datetime(2026, 12, 1, tzinfo=UTC)`).

- [ ] **Step 1: Write the failing tests** in `test_listing.py`, using `make_listing`:

```python
def test_listings_with_the_same_source_and_job_id_are_equal(make_listing):
    original = make_listing(description="Build APIs.")
    edited_at_source = make_listing(description="Build APIs and pipelines.")
    assert original == edited_at_source
    assert len({original, edited_at_source}) == 1

def test_the_same_job_id_from_two_sources_gives_two_listings(make_listing):
    assert make_listing(source="himalayas") != make_listing(source="remotive")

@pytest.mark.parametrize("field_name", ["source", "source_job_id", "title", "url"])
@pytest.mark.parametrize("blank_value", ["", "   "])
def test_a_listing_refuses_a_blank_required_field(make_listing, field_name, blank_value):
    with pytest.raises(ValueError, match=field_name):
        make_listing(**{field_name: blank_value})

def test_a_listing_refuses_a_posting_date_without_a_timezone(make_listing):
    with pytest.raises(ValueError, match="posted_at"):
        make_listing(posted_at=datetime(2026, 12, 1))  # noqa: DTZ001 - the naive date is the input under test

def test_a_listing_accepts_a_posting_date_in_any_timezone(make_listing):
    gulf_time = timezone(timedelta(hours=4))
    listing = make_listing(posted_at=datetime(2026, 12, 1, 4, tzinfo=gulf_time))
    assert listing.posted_at == datetime(2026, 12, 1, tzinfo=UTC)

def test_a_listing_cannot_be_changed(make_listing):
    listing = make_listing()
    with pytest.raises(FrozenInstanceError):
        listing.title = "Changed"  # type: ignore[misc]
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/contexts/job_discovery/test_listing.py --no-cov`
Expected: FAIL with `ModuleNotFoundError: No module named 'jobler.contexts'`

- [ ] **Step 3: Implement `Listing` in `listing.py`** with the signature, equality and validation in the Interfaces block. The module docstring says what a Listing is, in the words of `CONTEXT.md`.

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run pytest tests/contexts/job_discovery/test_listing.py --no-cov`
Expected: PASS (13 tests)

- [ ] **Step 5: Review, check and commit**

Run the `clean-code-reviewer` agent on the uncommitted change and fix what holds up. Then run `make check` and expect every hook to pass, including import-linter now that `jobler.contexts` exists.

```bash
git add src/jobler/contexts tests
git commit -m "feat: add the Listing, one job as a single Source reports it"
```

### Task 2: Job

**Files:**
- Create: `src/jobler/contexts/job_discovery/job.py`
- Test: `tests/contexts/job_discovery/test_job.py`

**Interfaces:**
- Consumes: `Listing` and the `make_listing` fixture from Task 1.
- Produces:
  - `Attribution(source: str, url: str)`, a `@dataclass(frozen=True)`: the "via [Source]" link one Listing requires.
  - `Job(listings: tuple[Listing, ...])`, a `@dataclass(frozen=True)`. `__post_init__` raises `ValueError` naming `listings` when the tuple is empty. Read-only properties `title`, `company`, `location`, `description` (all `str`) and `posted_at` (`datetime`) come from the first Listing. Property `attributions -> tuple[Attribution, ...]` gives one Attribution per Listing, in the Listings' order.

- [ ] **Step 1: Write the failing tests** in `test_job.py`:

```python
def test_a_job_shows_its_first_listings_details(make_listing):
    first = make_listing(title="Backend Engineer", company="Acme")
    second = make_listing(source="remotive", title="Python Developer", company="Acme Inc")
    job = Job(listings=(first, second))
    assert (job.title, job.company) == ("Backend Engineer", "Acme")
    assert job.location == first.location
    assert job.description == first.description
    assert job.posted_at == first.posted_at

def test_a_job_gives_the_attribution_of_every_listing_in_order(make_listing):
    first = make_listing(source="himalayas", url="https://himalayas.app/jobs/job-1")
    second = make_listing(source="remotive", url="https://remotive.com/jobs/job-1")
    job = Job(listings=(first, second))
    assert job.attributions == (
        Attribution(source="himalayas", url="https://himalayas.app/jobs/job-1"),
        Attribution(source="remotive", url="https://remotive.com/jobs/job-1"),
    )

def test_a_job_needs_at_least_one_listing():
    with pytest.raises(ValueError, match="listings"):
        Job(listings=())
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/contexts/job_discovery/test_job.py --no-cov`
Expected: FAIL with `ModuleNotFoundError: No module named 'jobler.contexts.job_discovery.job'`

- [ ] **Step 3: Implement `Attribution` and `Job` in `job.py`** as in the Interfaces block. The module docstring notes that until Deduplication (milestone 5) every Job has one Listing, and that Deduplication replaces the "first Listing" rule.

- [ ] **Step 4: Run the whole suite with the coverage gate**

Run: `make test`
Expected: PASS (16 tests), total coverage at least 80%

- [ ] **Step 5: Review, check and commit**

Run the `clean-code-reviewer` agent on the uncommitted change and fix what holds up. Then run `make check` and expect every hook to pass.

```bash
git add src/jobler/contexts/job_discovery/job.py tests/contexts/job_discovery/test_job.py
git commit -m "feat: add the Job, one real opening made of one or more Listings"
```

### Finish

Update step 1.1 in `docs/roadmap.md`: status `building`, and link the PR once it opens (commit `docs: mark step 1.1 as building`). Push, open the PR, wait for CI, merge, pull `main`, delete the branch. Then set the status to `done` in the first commit of step 1.2.
