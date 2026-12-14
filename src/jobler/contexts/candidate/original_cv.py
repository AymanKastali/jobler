"""The Original CV: the file the Candidate uploaded, kept unchanged with its markdown text.

A CV's format is read from its bytes, never from its file name, which the Candidate's browser sends
and which can say anything.
"""

import io
import zipfile
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

_PDF_SIGNATURE = b"%PDF-"
_DOCX_MAIN_PART = "word/document.xml"


class CvFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"


class UnsupportedCvFormat(Exception):
    """The file is neither a PDF nor a DOCX."""


def recognise_cv_format(document: bytes) -> CvFormat:
    """The CV's format: a PDF by its signature, a DOCX by the ZIP part that holds its text."""
    if document.startswith(_PDF_SIGNATURE):
        return CvFormat.PDF
    if _is_docx(document):
        return CvFormat.DOCX
    message = "the file is neither a PDF nor a DOCX"
    raise UnsupportedCvFormat(message)


def _is_docx(document: bytes) -> bool:
    # A broken archive can fail with any of these, even while zipfile.is_zipfile accepts it.
    try:
        with zipfile.ZipFile(io.BytesIO(document)) as zip_file:
            return _DOCX_MAIN_PART in zip_file.namelist()
    except zipfile.BadZipFile, ValueError, EOFError:
        return False


@dataclass(frozen=True)
class CvUpload:
    """A file as the Candidate uploaded it, before Jobler has read it."""

    file_name: str
    document: bytes


@dataclass(frozen=True)
class OriginalCv:
    """The uploaded CV, its recognised format, its fingerprint and the markdown read from it."""

    file_name: str
    cv_format: CvFormat
    document: bytes
    sha256: str
    uploaded_at: datetime
    markdown: str
