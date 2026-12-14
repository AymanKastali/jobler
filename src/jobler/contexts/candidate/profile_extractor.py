"""The Profile Extractor: reads a Profile Draft from the Original CV's markdown with the LLM."""

from typing import Protocol

from jobler.contexts.candidate.profile import ProfileDraft, ProfileExtraction
from jobler.infrastructure.structured_llm import StructuredLlm, load_prompt

PROFILE_EXTRACTION_PROMPT = load_prompt(
    "jobler.contexts.candidate", "profile_extraction", "v1", data_tags=("cv",)
)


class ProfileExtractor(Protocol):
    """Reads a Profile Draft from a CV."""

    async def extract_profile(self, cv_markdown: str) -> ProfileDraft:
        """The Profile Draft the CV supports, with empty Location Preferences."""
        ...


class LlmProfileExtractor:
    """Extracts the Profile Draft with the Structured LLM and the v1 extraction prompt."""

    def __init__(self, structured_llm: StructuredLlm) -> None:
        self._structured_llm = structured_llm

    async def extract_profile(self, cv_markdown: str) -> ProfileDraft:
        extraction = await self._structured_llm.generate(
            PROFILE_EXTRACTION_PROMPT, {"cv": cv_markdown}, ProfileExtraction
        )
        return ProfileDraft.model_validate(extraction.model_dump())
