"""The Judge: scores one Shortlisted Job against the Profile with a typed Match.

The Job text is untrusted, so it reaches the model only as a delimited data block, and the answer is
checked against the Profile before anyone sees it.
"""

from typing import Protocol

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.job_discovery.job import Job, format_job_text
from jobler.contexts.matching.match import Match
from jobler.contexts.matching.profile_texts import judged_profile_json
from jobler.infrastructure.structured_llm import StructuredLlm, load_prompt

# About 5,000 tokens: with the Profile, the prompt and the answer, it fits a 16,384-token context.
MAX_JUDGED_DESCRIPTION_CHARACTERS = 20_000
CUT_DESCRIPTION_MARKER = (
    "\n[The description was cut here: "
    f"it is longer than {MAX_JUDGED_DESCRIPTION_CHARACTERS:,} characters.]"
)

MATCH_JUDGEMENT_PROMPT = load_prompt(
    "jobler.contexts.matching", "match_judgement", "v1", data_tags=("profile", "job")
)


class Judge(Protocol):
    """Scores a Job against the Profile."""

    async def judge(self, profile: Profile, job: Job) -> Match:
        """The Match of the Job for the Profile."""
        ...


class LlmJudge:
    """Judges with the Structured LLM and the v1 match judgement prompt."""

    def __init__(self, structured_llm: StructuredLlm) -> None:
        self._structured_llm = structured_llm

    async def judge(self, profile: Profile, job: Job) -> Match:
        data_blocks = {"profile": judged_profile_json(profile), "job": _judged_job_text(job)}
        answer = await self._structured_llm.generate(MATCH_JUDGEMENT_PROMPT, data_blocks, Match)
        return _checked_against_profile(answer, profile)


def _judged_job_text(job: Job) -> str:
    """The Job text, its description cut to what the context holds, with a marker when cut."""
    description = job.description_text
    is_too_long = len(description) > MAX_JUDGED_DESCRIPTION_CHARACTERS
    if is_too_long:
        description = description[:MAX_JUDGED_DESCRIPTION_CHARACTERS] + CUT_DESCRIPTION_MARKER
    return format_job_text(job, description)


def _checked_against_profile(answer: Match, profile: Profile) -> Match:
    """The answer without skills that contradict the Profile; the score stands as given.

    A matched skill the Profile does not list would credit the Candidate with a skill they never
    stated, and a missing skill the Profile lists is not missing.
    """
    profile_skills = {skill.casefold() for skill in profile.skills}
    matched_skills = tuple(
        skill for skill in answer.matched_skills if skill.casefold() in profile_skills
    )
    missing_skills = tuple(
        skill for skill in answer.missing_skills if skill.casefold() not in profile_skills
    )
    return answer.model_copy(
        update={"matched_skills": matched_skills, "missing_skills": missing_skills}
    )
