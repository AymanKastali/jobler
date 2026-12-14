"""The CV Converter on Docling, the one module that imports it.

OCR stays off: scanned CVs without a text layer are not supported yet. The layout models run on the
device the settings name, the CPU by default, so the GPU stays free for the chat model.
"""

import asyncio
import io

from docling.datamodel.accelerator_options import AcceleratorOptions
from docling.datamodel.base_models import ConversionStatus, DocumentStream, InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling.exceptions import ConversionError

from jobler.contexts.candidate.cv_converter import UnreadableCv
from jobler.contexts.candidate.original_cv import CvFormat

# The message names the failure, never the CV's text.
_UNREADABLE_MESSAGE = "Docling could not read the {cv_format} CV"


class DoclingCvConverter:
    """Converts PDF and DOCX CVs to markdown with Docling."""

    def __init__(self, device: str) -> None:
        pdf_pipeline = PdfPipelineOptions(
            do_ocr=False, accelerator_options=AcceleratorOptions(device=device)
        )
        self._converter = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pdf_pipeline)}
        )

    async def to_markdown(self, document: bytes, cv_format: CvFormat) -> str:
        # Docling is synchronous and slow, so it runs off the event loop.
        return await asyncio.to_thread(self._convert, document, cv_format)

    def _convert(self, document: bytes, cv_format: CvFormat) -> str:
        unreadable_message = _UNREADABLE_MESSAGE.format(cv_format=cv_format)
        cv_stream = DocumentStream(name=f"cv.{cv_format}", stream=io.BytesIO(document))
        try:
            result = self._converter.convert(cv_stream)
        except ConversionError as error:
            raise UnreadableCv(unreadable_message) from error
        if result.status is not ConversionStatus.SUCCESS:
            raise UnreadableCv(unreadable_message)
        return result.document.export_to_markdown()
