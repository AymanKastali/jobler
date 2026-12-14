"""The whole upload against the real Docling and the local Qwen: run with make test-local."""

from datetime import UTC, datetime

import pytest
from synthetic_cv import SYNTHETIC_CV_LINES, build_docx

from jobler.contexts.candidate.docling_cv_converter import DoclingCvConverter
from jobler.contexts.candidate.original_cv import CvUpload
from jobler.contexts.candidate.original_cv_store import InMemoryOriginalCvStore
from jobler.contexts.candidate.profile_extractor import LlmProfileExtractor
from jobler.infrastructure.langchain_structured_llm import LangChainStructuredLlm, LlmConnection
from jobler.infrastructure.llm_cache import CachingStructuredLlm, InMemoryLlmCache
from jobler.settings import Settings
from jobler.workflows.profile import draft_profile_from_cv

pytestmark = pytest.mark.ollama


async def test_a_synthetic_cv_becomes_a_profile_draft_through_the_real_model() -> None:
    settings = Settings(_env_file=None)
    connection = LlmConnection(
        provider=settings.llm_provider,
        model=settings.llm_model,
        base_url=settings.llm_base_url,
        context_tokens=settings.llm_context_tokens,
        timeout_seconds=settings.llm_timeout_seconds,
    )
    chat_model = LangChainStructuredLlm(connection)
    structured_llm = CachingStructuredLlm(chat_model, InMemoryLlmCache(), settings.llm_model)
    upload = CvUpload(file_name="jane-doe.docx", document=build_docx(SYNTHETIC_CV_LINES))

    draft = await draft_profile_from_cv(
        upload,
        DoclingCvConverter("cpu"),
        InMemoryOriginalCvStore(),
        LlmProfileExtractor(structured_llm),
        lambda: datetime.now(UTC),
    )
    await chat_model.aclose()

    assert "Backend Engineer" in draft.title
    assert "Acme Analytics" in {entry.employer for entry in draft.experience}
    assert "PostgreSQL" in draft.skills
