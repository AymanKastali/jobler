"""Drafting a Profile from an uploaded CV: recognise, convert, check, keep, extract."""

import hashlib
from datetime import UTC, datetime

import pytest
from candidate_fakes import CV_MARKDOWN, DRAFT, FakeConverter, RecordingExtractor
from synthetic_cv import SYNTHETIC_CV_LINES, build_docx

from jobler.contexts.candidate.cv_converter import UnreadableCv
from jobler.contexts.candidate.original_cv import CvFormat, CvUpload, UnsupportedCvFormat
from jobler.contexts.candidate.original_cv_store import InMemoryOriginalCvStore
from jobler.contexts.candidate.profile import ProfileDraft
from jobler.infrastructure.structured_llm import LlmUnavailable
from jobler.workflows.profile import MAX_CV_CHARACTERS, CvTooLong, draft_profile_from_cv

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
DOCX_UPLOAD = CvUpload(file_name="jane-doe.docx", document=build_docx(SYNTHETIC_CV_LINES))


def fixed_clock() -> datetime:
    return NOW


async def draft_with(
    upload: CvUpload = DOCX_UPLOAD,
    converter: FakeConverter | None = None,
    store: InMemoryOriginalCvStore | None = None,
    extractor: RecordingExtractor | None = None,
) -> ProfileDraft:
    return await draft_profile_from_cv(
        upload,
        converter or FakeConverter(),
        store or InMemoryOriginalCvStore(),
        extractor or RecordingExtractor(),
        fixed_clock,
    )


async def test_an_upload_returns_the_draft_and_keeps_the_original_cv() -> None:
    store = InMemoryOriginalCvStore()

    draft = await draft_with(store=store)

    assert draft == DRAFT
    original_cv = await store.load()
    assert original_cv is not None
    assert original_cv.document == DOCX_UPLOAD.document
    assert original_cv.cv_format is CvFormat.DOCX
    assert original_cv.file_name == "jane-doe.docx"
    assert original_cv.sha256 == hashlib.sha256(DOCX_UPLOAD.document).hexdigest()
    assert original_cv.uploaded_at == NOW
    assert original_cv.markdown == CV_MARKDOWN


async def test_an_unsupported_file_is_refused_before_conversion() -> None:
    converter = FakeConverter()
    text_upload = CvUpload(file_name="cv.txt", document=b"Jane Doe, Backend Engineer")

    with pytest.raises(UnsupportedCvFormat):
        await draft_with(upload=text_upload, converter=converter)

    assert converter.calls == 0


async def test_an_unreadable_file_is_not_stored() -> None:
    store = InMemoryOriginalCvStore()

    with pytest.raises(UnreadableCv):
        await draft_with(converter=FakeConverter(UnreadableCv("unreadable")), store=store)

    assert await store.load() is None


@pytest.mark.parametrize(
    ("markdown", "error"),
    [
        ("", UnreadableCv),
        ("  \n| |\n", UnreadableCv),
        ("<!-- image -->\n\n<!-- image -->", UnreadableCv),
        ("x" * 40_001, CvTooLong),
    ],
    ids=["empty", "no words", "only image placeholders", "too long"],
)
async def test_empty_or_too_long_markdown_is_refused_before_the_llm(
    markdown: str, error: type[Exception]
) -> None:
    store = InMemoryOriginalCvStore()
    extractor = RecordingExtractor()

    with pytest.raises(error):
        await draft_with(converter=FakeConverter(markdown), store=store, extractor=extractor)

    assert extractor.received == []
    assert await store.load() is None


async def test_markdown_of_exactly_the_limit_is_accepted() -> None:
    extractor = RecordingExtractor()
    longest_markdown = "x" * MAX_CV_CHARACTERS

    await draft_with(converter=FakeConverter(longest_markdown), extractor=extractor)

    assert extractor.received == [longest_markdown]


async def test_an_llm_failure_leaves_the_original_cv_stored() -> None:
    store = InMemoryOriginalCvStore()
    failing_extractor = RecordingExtractor(LlmUnavailable("down"))

    with pytest.raises(LlmUnavailable):
        await draft_with(store=store, extractor=failing_extractor)

    assert await store.load() is not None
