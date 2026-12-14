"""The LLM Judge asks the Structured LLM for a Match, and keeps it honest against the Profile."""

from collections.abc import Callable, Mapping

from pydantic import BaseModel

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.job_discovery.job import Job, format_job_text
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.matching.judge import (
    CUT_DESCRIPTION_MARKER,
    MATCH_JUDGEMENT_PROMPT,
    MAX_JUDGED_DESCRIPTION_CHARACTERS,
    LlmJudge,
)
from jobler.contexts.matching.match import Fit, Match
from jobler.contexts.matching.profile_texts import judged_profile_json
from jobler.infrastructure.structured_llm import Prompt

type MakeListing = Callable[..., Listing]

PROFILE = Profile(title="Backend Engineer", skills=("Python", "FastAPI"))
ANSWER = Match(
    score=82,
    matched_skills=("Python",),
    missing_skills=("Kubernetes",),
    seniority_fit=Fit.STRONG,
    location_fit=Fit.UNKNOWN,
    explanation="Fits.",
)


class RecordingLlm:
    """A Structured LLM that records its calls and answers with a fixed Match."""

    def __init__(self, answer: Match = ANSWER) -> None:
        self.answer = answer
        self.calls: list[tuple[Prompt, Mapping[str, str]]] = []

    async def generate[T: BaseModel](
        self, prompt: Prompt, data: Mapping[str, str], schema: type[T]
    ) -> T:
        self.calls.append((prompt, data))
        return schema.model_validate(self.answer.model_dump())


async def test_the_judge_uses_match_judgement_v1_with_both_blocks(
    make_listing: MakeListing,
) -> None:
    llm = RecordingLlm()
    job = Job((make_listing(),))

    match = await LlmJudge(llm).judge(PROFILE, job)

    [(prompt, data)] = llm.calls
    assert (prompt.name, prompt.version, prompt.data_tags) == (
        "match_judgement",
        "v1",
        ("profile", "job"),
    )
    assert data == {"profile": judged_profile_json(PROFILE), "job": job.text}
    assert match == ANSWER


async def test_a_long_description_is_cut_with_a_marker(make_listing: MakeListing) -> None:
    llm = RecordingLlm()
    job = Job((make_listing(description="a" * 25_000),))

    await LlmJudge(llm).judge(PROFILE, job)

    cut_description = "a" * MAX_JUDGED_DESCRIPTION_CHARACTERS + CUT_DESCRIPTION_MARKER
    assert llm.calls[0][1]["job"] == format_job_text(job, cut_description)


async def test_an_invented_matched_skill_is_dropped(make_listing: MakeListing) -> None:
    llm = RecordingLlm(ANSWER.model_copy(update={"matched_skills": ("Python", "Rust")}))

    match = await LlmJudge(llm).judge(PROFILE, Job((make_listing(),)))

    assert match.matched_skills == ("Python",)
    assert match.score == 82


async def test_a_missing_skill_the_profile_lists_is_dropped(make_listing: MakeListing) -> None:
    llm = RecordingLlm(ANSWER.model_copy(update={"missing_skills": ("fastapi", "Kubernetes")}))

    match = await LlmJudge(llm).judge(PROFILE, Job((make_listing(),)))

    assert match.missing_skills == ("Kubernetes",)


async def test_a_matched_skill_differing_only_in_case_is_kept(make_listing: MakeListing) -> None:
    llm = RecordingLlm(ANSWER.model_copy(update={"matched_skills": ("python",)}))

    match = await LlmJudge(llm).judge(PROFILE, Job((make_listing(),)))

    assert match.matched_skills == ("python",)


def test_the_prompt_tells_the_model_the_posting_is_data() -> None:
    assert "third party" in MATCH_JUDGEMENT_PROMPT.text
    assert "never" in MATCH_JUDGEMENT_PROMPT.text
