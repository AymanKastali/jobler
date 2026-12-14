# Jobler — Domain Context

The ubiquitous language of Jobler. Use these terms in conversation, code, tests and docs. Each term has one meaning, and the **Avoid** column lists the synonyms that blur it. When a concept is hard to name with these words, the model is probably wrong: update this file first, then the code.

Scope and the reasons behind it live in [the design](docs/superpowers/specs/2026-12-14-jobler-design.md).

## Core idea

Jobler **searches for the Candidate**. Job boards wait for Candidates to browse; Jobler gathers Listings from legal Sources, merges them into Jobs, and ranks each Job by how well it Matches the Candidate's Profile. It then helps the Candidate apply and track Applications.

**Core domain: Matching.** This is where Jobler differs from every job board, so it gets the deepest modeling and the evals. Job Discovery, Application Tracking and CV Studio are supporting. PDF rendering, HTTP and storage are generic.

## Bounded contexts

| Context | Owns | Talks to others through |
|---|---|---|
| **Candidate** | Profile, Original CV | Profile (read by Matching and CV Studio) |
| **Job Discovery** | Source, Source Adapter, Listing, Job, Search, Query Plan | Jobs and Search results |
| **Matching** (core) | Match, Match Score, Match Reasons, Shortlist | Matches attached to Jobs |
| **Application Tracking** | Application, Application Status, Status Change | Job IDs, CV Version IDs |
| **CV Studio** | CV Version, Tailored CV, Cover Letter, Claim, Grounding Check, Tailoring Run | Profile, Original CV, Job |

Each Source Adapter is an **anti-corruption layer**: it translates a Source's own schema into Listings, and nothing outside the adapter sees that schema.

## Glossary

### Candidate

| Term | Meaning | Avoid |
|---|---|---|
| **Candidate** | The person Jobler searches for. One per installation for now. | user (in domain code), applicant, seeker |
| **Profile** | What Jobler knows about the Candidate: title, skills, experience, seniority, education, languages and Location Preferences. Extracted from the Original CV or entered by hand, always editable. | resume data, user info |
| **Location Preferences** | Where the Candidate wants to work: preferred countries, open to relocation, countries with work authorisation, remote preference. Chosen by the Candidate, never read from a CV. (Where they live now is part of the Profile's contact details.) | — |
| **Profile Draft** | The Profile extracted from the Original CV that the Candidate has not saved yet. They review and edit it first. | extracted profile, parsed CV |
| **Original CV** | The CV file the Candidate uploaded, kept unchanged. The source of truth for every Grounding Check. | base resume, master CV |

### Job Discovery

| Term | Meaning | Avoid |
|---|---|---|
| **Source** | An external provider that legally allows programmatic access to jobs (e.g. Adzuna, Himalayas, a Company Board platform). | provider, feed, site |
| **Source Adapter** | The module that fetches from one Source, honours its Source Terms, and translates its data into Listings. | scraper, crawler, connector |
| **Source Terms** | A Source's obligations: Attribution, rate limits, retention, redistribution rules. | — |
| **Company Board** | One company's public job board on Greenhouse, Lever or Ashby. Downloaded whole, filtered locally. | career page scraper |
| **Listing** | One job as a single Source reports it. | posting, ad, raw job |
| **Job** | One real opening, merged from one or more Listings (Deduplication). Carries every Listing's Source link. | position, vacancy, role (as an entity) |
| **Deduplication** | Merging Listings that describe the same opening into one Job. | — |
| **Attribution** | The visible "via [Source]" link that Source Terms require. | credit |
| **Injection Scan** | Checking a Job's description for instructions aimed at the LLM before any LLM reads it. A flagged Job stays listed with a warning; its description is withheld from the Judge and tailoring. | sanitising, filtering |
| **Low-detail Job** | A Job whose only Listings carry a snippet, not a full description (e.g. Jooble). Its Match is marked less certain. | — |
| **Expired at source** | The Listing no longer exists at its Source, or its Source's expiry date has passed. Untracked Jobs are then deleted; tracked Jobs stay as the Candidate's records. | stale, dead |
| **Coverage Gap** | A region or market with no legal Source of full listings. Stated openly in the UI and README. | — |
| **Search** | One on-demand run of the search loop, with its Filters, Query Plans and results. Running, completed or interrupted. | query (for the whole run), sync |
| **Search attempt** | One pass of plan, fetch, rank and judge within a Search. Broadening starts the next. | iteration, round |
| **Interrupted Search** | A Search that stopped before finishing, with a reason (model unreachable, store unreachable, unexpected, restarted, shutdown), that the Candidate can resume from its last checkpoint. | failed search, crashed search |
| **Filters** | Constraints the Candidate sets on a Search: country, workplace, minimum Match Score, date posted, Source, company, salary, keywords. A Job a Source did not describe (no salary, say) is never filtered out for it. | criteria |
| **Workplace** | Where a Job's work happens: remote, hybrid or on-site. | work mode, location type |
| **Country Scope** | Countries a Search covers: the country Filter if set, else the Profile's preferred countries, plus remote Jobs. | — |
| **Query Plan** | The titles and keywords the LLM derives from the Profile for one Search attempt, adapted to each Source. | expansion |
| **Broadening** | Loosening the Query Plan when a Search attempt finds too few strong Matches. | retry (alone) |

### Matching

| Term | Meaning | Avoid |
|---|---|---|
| **Hybrid Retrieval** | Ranking Jobs by keyword (full-text search) and meaning (embeddings), fused with reciprocal rank fusion. | vector search (alone) |
| **Rerank** | Reordering the top Hybrid Retrieval results against the Profile with a cross-encoder reranker. | — |
| **Job text** | The title, company, location and plain-text description that retrieval, Rerank and the Judge read. | — |
| **Shortlist** | The top Jobs after Rerank that the Judge scores (default 40, set by `JOBLER_SHORTLIST_SIZE`). | top-k |
| **Judge** | The LLM step that scores a Shortlisted Job against the Profile with a typed result. | evaluator (in domain code; "eval" means the test suite) |
| **Match** | The Judge's verdict on one Job for one Profile: Match Score plus Match Reasons. | result, rating |
| **Match Score** | 0–100 fit of a Job to the Profile. | relevance, similarity |
| **Match Reasons** | Matched skills, missing skills, seniority fit, location fit, and a short explanation. | — |
| **Fit** | How well one side of a Job suits the Profile: strong, partial, weak or unknown. Used for seniority fit and location fit in Match Reasons. | — |
| **Strong Match** | A Match whose Match Score reaches the strong threshold (default 60). Broadening counts these. | good match |
| **New Job** | A Job first seen since the previous Search completed. | — |
| **Match Rating** | The Candidate's own relevance label for one Job against their Profile, collected to evaluate ranking. | annotation, label (in domain code) |

### Application Tracking

| Term | Meaning | Avoid |
|---|---|---|
| **Application** | The Candidate's tracked interest in one Job, from saving it onwards. | saved job (as an entity), bookmark |
| **Application Status** | saved → applied → interviewing → offer / rejected, or withdrawn. | stage, state |
| **Status Change** | One dated move between Application Statuses, with an optional note. | — |
| **Not Interested** | The Candidate dismissed a Job; it stops appearing in Searches. | hidden, blacklisted |

### CV Studio

| Term | Meaning | Avoid |
|---|---|---|
| **CV Version** | Any CV derived from the Original CV, with lineage to its parent. | copy, draft |
| **Enhanced CV** | A CV Version improved for clarity and impact, not aimed at one Job. | — |
| **Tailored CV** | A CV Version aimed at one Job. | customised resume |
| **Cover Letter** | A letter written for one Job. | — |
| **Claim** | One factual statement in generated text (a skill, employer, date, achievement). | — |
| **Grounding Check** | Verifying every Claim against the Original CV and Profile. Each Claim is Supported or Unsupported. | fact check, hallucination check |
| **Unsupported Claim** | A Claim the Original CV and Profile don't back. Revision tries to fix it first; any that remain the Candidate must accept or remove before PDF export. | hallucination (in domain code) |
| **Revision** | One automatic round of rewriting or dropping Unsupported Claims, followed by a new Grounding Check (at most 2 rounds). | retry, regeneration |
| **Tailoring Run** | One run of drafting, Grounding Check and Revision for a CV Version or Cover Letter. It pauses for Candidate review when Unsupported Claims remain and can resume later. | job, task |

### Shared

| Term | Meaning | Avoid |
|---|---|---|
| **LLM Cache** | Stored LLM answers, keyed by model, Prompt Version and a hash of the input, so the same question is never paid for twice. | memo, response cache |
| **Prompt Version** | One fixed wording of a prompt, kept as a file in the repo. Changing the wording makes a new version. | prompt revision |
