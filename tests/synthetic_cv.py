"""Synthetic CV files built in code, so no real CV, PDF or DOCX is ever committed."""

import io
import zipfile
from collections.abc import Sequence

import docx

SYNTHETIC_CV_LINES = (
    "Jane Doe",
    "Backend Engineer",
    "Experience",
    "Senior Backend Engineer at Acme Analytics, 2021 to 2026",
    "Built data APIs in Python and PostgreSQL.",
    "Skills: Python, PostgreSQL, FastAPI",
)

_PDF_LINE_HEIGHT_POINTS = 16
_PDF_FIRST_LINE_Y_POINTS = 760


def build_zip(members: dict[str, bytes]) -> bytes:
    """A ZIP archive holding each member's bytes under its name."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zip_file:
        for name, content in members.items():
            zip_file.writestr(name, content)
    return archive.getvalue()


def build_docx(lines: Sequence[str]) -> bytes:
    """A DOCX with one paragraph per line."""
    document = docx.Document()
    for line in lines:
        document.add_paragraph(line)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def build_pdf(lines: Sequence[str]) -> bytes:
    """A one-page PDF whose text layer holds the lines, in Helvetica, top to bottom."""
    first_line_position = f"72 {_PDF_FIRST_LINE_Y_POINTS} Td {_PDF_LINE_HEIGHT_POINTS} TL"
    text_operations = [f"BT /F1 12 Tf {first_line_position}"]
    text_operations += [f"({_escaped_pdf_text(line)}) Tj T*" for line in lines]
    text_operations.append("ET")
    content_stream = "\n".join(text_operations).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content_stream), content_stream),
    ]
    return _pdf_file(objects)


def _escaped_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_file(objects: Sequence[bytes]) -> bytes:
    """Number the objects from 1, and write the cross-reference table their offsets need."""
    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref_offset = len(output)
    output += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    output += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    output += b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1)
    output += b"startxref\n%d\n%%%%EOF\n" % xref_offset
    return bytes(output)
