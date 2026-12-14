"""The Profile Extractor asks the Structured LLM for a ProfileExtraction from the CV's markdown."""

from collections.abc import Mapping

from pydantic import BaseModel

from jobler.contexts.candidate.profile import LocationPreferences, ProfileExtraction
from jobler.contexts.candidate.profile_extractor import (
    PROFILE_EXTRACTION_PROMPT,
    LlmProfileExtractor,
)
from jobler.infrastructure.structured_llm import Prompt

CV_MARKDOWN = "# Jane Doe\n\nBackend Engineer at Acme Analytics"
EXTRACTION = ProfileExtraction(title="Backend Engineer", skills=("Python",))


class RecordingStructuredLlm:
    """Records what it was asked and answers with EXTRACTION."""

    def __init__(self) -> None:
        self.prompt: Prompt | None = None
        self.data: Mapping[str, str] | None = None
        self.schema: type[BaseModel] | None = None

    async def generate[T: BaseModel](
        self, prompt: Prompt, data: Mapping[str, str], schema: type[T]
    ) -> T:
        self.prompt, self.data, self.schema = prompt, data, schema
        return schema.model_validate(EXTRACTION.model_dump())


async def test_the_v1_extraction_prompt_is_sent_with_the_cv_as_data() -> None:
    structured_llm = RecordingStructuredLlm()

    await LlmProfileExtractor(structured_llm).extract_profile(CV_MARKDOWN)

    assert structured_llm.prompt is not None
    assert (structured_llm.prompt.name, structured_llm.prompt.version) == (
        "profile_extraction",
        "v1",
    )
    assert structured_llm.data == {"cv": CV_MARKDOWN}
    assert structured_llm.schema is ProfileExtraction


async def test_the_extraction_becomes_a_draft_with_empty_location_preferences() -> None:
    draft = await LlmProfileExtractor(RecordingStructuredLlm()).extract_profile(CV_MARKDOWN)

    assert draft.title == "Backend Engineer"
    assert draft.skills == ("Python",)
    assert draft.location_preferences == LocationPreferences()


def test_the_prompt_file_tells_the_model_the_cv_is_data() -> None:
    assert "<cv>" in PROFILE_EXTRACTION_PROMPT.text
    assert PROFILE_EXTRACTION_PROMPT.data_tags == ("cv",)
