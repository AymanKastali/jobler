"""What retrieval, Rerank and the Judge read of a Profile, built in one place."""

import json

from jobler.contexts.candidate.profile import Profile

# qwen3-embedding reads a query with its task named (design §5).
JOB_RETRIEVAL_INSTRUCTION = "Given a candidate's profile, retrieve job postings that fit it"

_SKILL_SEPARATOR = ", "


def profile_query_text(profile: Profile) -> str:
    """The Profile as short labelled lines, each left out when its field is empty."""
    seniority = profile.seniority.value if profile.seniority else ""
    years_of_experience = (
        str(profile.years_of_experience) if profile.years_of_experience is not None else ""
    )
    labelled_fields = (
        ("Title", profile.title),
        ("Seniority", seniority),
        ("Years of experience", years_of_experience),
        ("Skills", _SKILL_SEPARATOR.join(profile.skills)),
        ("Summary", profile.summary),
    )
    return "\n".join(f"{label}: {value}" for label, value in labelled_fields if value)


def keyword_phrases(profile: Profile) -> tuple[str, ...]:
    """The title and each skill: a Job matching more of them ranks higher by keyword."""
    return (profile.title, *profile.skills)


def judged_profile_json(profile: Profile) -> str:
    """The Profile the Judge reads: the contact is only where the Candidate lives.

    The name, email, phone and links play no part in fit, so they never reach the model. The
    location stays, because location fit for an on-site Job depends on it.
    """
    judged_profile = profile.model_dump(mode="json", exclude={"contact"})
    judged_profile["contact"] = {"location": profile.contact.location}
    return json.dumps(judged_profile)
