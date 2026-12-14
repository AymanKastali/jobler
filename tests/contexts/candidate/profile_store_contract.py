"""The behaviour every Profile Store must have, run against each implementation."""

from jobler.contexts.candidate.profile import (
    Contact,
    EducationEntry,
    ExperienceEntry,
    LanguageSkill,
    LocationPreferences,
    Profile,
    RemotePreference,
    Seniority,
)
from jobler.contexts.candidate.profile_store import ProfileStore

FULL_PROFILE = Profile(
    contact=Contact(
        name="Jane Doe",
        email="jane@example.com",
        phone="+31 20 000 0000",
        location="Amsterdam",
        links=("https://example.com/jane",),
    ),
    title="Backend Engineer",
    summary="Builds data APIs.",
    seniority=Seniority.SENIOR,
    years_of_experience=6,
    skills=("Python", "PostgreSQL"),
    certifications=("Synthetic Cloud Associate",),
    experience=(
        ExperienceEntry(
            employer="Acme Analytics",
            role="Senior Backend Engineer",
            location="Remote",
            start="2021",
            end="2026",
            highlights=("Cut API latency in half.",),
        ),
    ),
    education=(
        EducationEntry(
            institution="Synthetic University",
            qualification="BSc",
            field_of_study="Computer Science",
            start="2014",
            end="2018",
        ),
    ),
    languages=(LanguageSkill(language="English", proficiency="fluent"),),
    location_preferences=LocationPreferences(
        preferred_countries=("NL", "DE"),
        open_to_relocation=True,
        work_authorised_countries=("NL",),
        remote=RemotePreference.NOT_WANTED,
    ),
)


class ProfileStoreContract:
    """Subclass and provide a `profile_store` fixture to run these against a store."""

    async def test_an_empty_store_has_no_profile(self, profile_store: ProfileStore) -> None:
        assert await profile_store.load() is None

    async def test_a_saved_profile_loads_back_equal(self, profile_store: ProfileStore) -> None:
        await profile_store.save(FULL_PROFILE)

        assert await profile_store.load() == FULL_PROFILE

    async def test_a_second_save_replaces_the_first(self, profile_store: ProfileStore) -> None:
        edited_profile = FULL_PROFILE.model_copy(update={"title": "Staff Engineer"})

        await profile_store.save(FULL_PROFILE)
        await profile_store.save(edited_profile)

        assert await profile_store.load() == edited_profile
