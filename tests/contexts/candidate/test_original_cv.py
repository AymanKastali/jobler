"""Recognising a CV's format from its bytes, never from its file name."""

import struct

import pytest
from synthetic_cv import build_zip

from jobler.contexts.candidate.original_cv import CvFormat, UnsupportedCvFormat, recognise_cv_format

# An end-of-archive record alone passes zipfile.is_zipfile, but points at a central directory
# 1000 bytes before the start of the file.
BROKEN_ZIP = b"PK\x05\x06" + struct.pack("<HHHHIIH", 0, 0, 1, 1, 46, 1000, 0)


def test_pdf_bytes_are_recognised() -> None:
    assert recognise_cv_format(b"%PDF-1.7\n...") is CvFormat.PDF


def test_docx_bytes_are_recognised() -> None:
    docx = build_zip({"word/document.xml": b"<w:document/>"})

    assert recognise_cv_format(docx) is CvFormat.DOCX


@pytest.mark.parametrize(
    "document",
    [build_zip({"xl/workbook.xml": b""}), BROKEN_ZIP, b"Jane Doe, Backend Engineer", b""],
    ids=["spreadsheet", "broken zip", "plain text", "empty"],
)
def test_anything_else_is_unsupported(document: bytes) -> None:
    with pytest.raises(UnsupportedCvFormat):
        recognise_cv_format(document)
