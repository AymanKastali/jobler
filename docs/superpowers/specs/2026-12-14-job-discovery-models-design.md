# The Job Discovery models: Listing and Job

Date: 2026-12-14
Status: Draft for approval
Roadmap: [milestone 1](../../roadmap.md)

## Intent and the why

Milestone 1 makes one Search work end to end: fetch from one Source, store the Jobs, return them through the API. Every later step of that slice passes the same two things around, so they come first: the **Listing** (one job as a single Source reports it) and the **Job** (one real opening, made of one or more Listings). Both terms are defined in `CONTEXT.md`.

This is also the first code in `src/`, so it sets the pattern a reviewer will judge the rest by: domain types named in the ubiquitous language, free of outside libraries, small and fully tested.

## Goals

- A `Listing` type and a `Job` type in the Job Discovery context, under `src/jobler/contexts/job_discovery/`.
- Unit tests that cover both, which also turns the 80% coverage gate on for the first time.

## Non-goals

- **Settings.** Nothing in this step reads a setting. Each setting arrives with the step that first reads it: the database URL, later in milestone 1 ([spec](2026-12-14-milestone-1-one-source-end-to-end-design.md)).
- **Source Terms.** It describes a Source Adapter's obligations, so it comes later in milestone 1 with the Source Adapter Protocol, the first code that reads it ([spec](2026-12-14-milestone-1-one-source-end-to-end-design.md)).
- **Fields no step of milestone 1 reads.** Each arrives with the feature that uses it:

  | Left out | Arrives with |
  |---|---|
  | Salary | The salary Filter |
  | Expiry date | The expiry and retention cleanup |
  | Countries, Workplace | Country Scope and the Filters |
  | Detail level, Low-detail Job | Jooble (milestone 5), the first Source that returns snippets |
  | Apply link | The job details page |

- **Deduplication** and the rule for choosing among several Listings (milestone 5).
- **Storage IDs.** The store assigns them later in milestone 1.

## Anti-goals

- Fields "for later" that nothing reads. Each later step adds the fields it uses.
- An outside library in these types (Pydantic, SQLModel). The models stay plain Python; the store and the adapters translate to and from them.

## The models

### Listing

One job as a single Source reports it. Immutable: it is a fact the Source reported, and nothing edits it.

| Field | Meaning |
|---|---|
| source | The Source that reported it, by name (e.g. `himalayas`) |
| source_job_id | That Source's own ID for the job |
| title | The job title, as the Source wrote it |
| company | The hiring company's name |
| location | Where the job is, as the Source wrote it (free text) |
| description | The job description, as the Source gave it |
| url | The job's page at the Source. It is also the Attribution link |
| posted_at | When the Source says the job was posted, timezone-aware |

- **Identity:** a Listing is identified by its `source` and `source_job_id` together, and two Listings with the same pair are equal even when other fields differ. A re-fetch of a job whose description the Source edited is the same Listing, so the store (milestone 1) updates it in place rather than keeping it twice.
- **Validation:** creating a Listing fails with an error when `source`, `source_job_id`, `title` or `url` is empty, or when `posted_at` has no timezone. The adapter (milestone 1) converts the Source's dates; the Listing only refuses a date it cannot place in time.

### Job

One real opening, made of one or more Listings. Immutable.

- It holds its Listings as an ordered collection, never empty; creating a Job with no Listings fails with an error.
- It shows its **first** Listing's title, company, location, description and posting date.
- It gives the Source and url of **every** Listing, for Attribution.
- Until Deduplication (milestone 5), every Job has exactly one Listing. It holds a collection rather than one Listing so the store's tables don't need a migration when Deduplication arrives. Deduplication then replaces the "first Listing" rule with its own.

## Constraints

- Python 3.14 syntax, per `CLAUDE.md`.
- The modules sit in the `contexts` layer of the import-linter contracts and import nothing from Jobler's other layers or from outside libraries. No new contract is added for the outside libraries: each wrapper's "only this module imports X" contract arrives with that wrapper (per `pyproject.toml`), and from then on it also keeps X out of these models.
- Names come from `CONTEXT.md`. A new term is added there first.
- The clean-code rules in `CLAUDE.md`, and a clean-code review before the commit.

## Left to the builder

- The module and file split inside `job_discovery/`, and whether each type is a frozen dataclass or another stdlib form.
- The names of the Job's accessors and the shape of the Attribution it gives.
- The test layout under `tests/`.
