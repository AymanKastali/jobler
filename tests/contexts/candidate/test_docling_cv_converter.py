"""Converting a CV to markdown with Docling; the PDF test needs Docling's layout models."""

import pytest
from synthetic_cv import SYNTHETIC_CV_LINES, build_docx, build_pdf, build_zip

from jobler.contexts.candidate.cv_converter import UnreadableCv
from jobler.contexts.candidate.docling_cv_converter import DoclingCvConverter
from jobler.contexts.candidate.original_cv import CvFormat


@pytest.fixture(scope="module")
def converter() -> DoclingCvConverter:
    return DoclingCvConverter(device="cpu")


async def test_a_docx_converts_to_markdown_holding_its_text(converter: DoclingCvConverter) -> None:
    markdown = await converter.to_markdown(build_docx(SYNTHETIC_CV_LINES), CvFormat.DOCX)

    assert "Backend Engineer" in markdown
    assert "Acme Analytics" in markdown


async def test_a_corrupt_docx_is_unreadable(converter: DoclingCvConverter) -> None:
    corrupt_docx = build_zip({"word/document.xml": b"<not xml"})

    with pytest.raises(UnreadableCv):
        await converter.to_markdown(corrupt_docx, CvFormat.DOCX)


@pytest.mark.models
async def test_a_pdf_converts_to_markdown_holding_its_text(converter: DoclingCvConverter) -> None:
    markdown = await converter.to_markdown(build_pdf(SYNTHETIC_CV_LINES), CvFormat.PDF)

    assert "Backend Engineer" in markdown
