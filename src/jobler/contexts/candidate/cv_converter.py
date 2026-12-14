"""Reading a CV's text: the converter that turns a PDF or DOCX into markdown."""

from typing import Protocol

from jobler.contexts.candidate.original_cv import CvFormat


class UnreadableCv(Exception):
    """The file is a PDF or DOCX, but no text could be read from it."""


class CvConverter(Protocol):
    """Turns a CV file into markdown that keeps its headings, lists and tables."""

    async def to_markdown(self, document: bytes, cv_format: CvFormat) -> str:
        """The CV's text as markdown; raises UnreadableCv when the file cannot be read."""
        ...
