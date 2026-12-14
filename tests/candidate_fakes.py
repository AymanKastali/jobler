"""Fakes of the Candidate context's outside services, shared by the workflow and API tests."""

from jobler.contexts.candidate.original_cv import CvFormat
from jobler.contexts.candidate.profile import ProfileDraft

CV_MARKDOWN = "# Jane Doe\n\nBackend Engineer"
DRAFT = ProfileDraft(title="Backend Engineer", skills=("Python", "PostgreSQL"))


class FakeConverter:
    """Answers with the configured markdown, or raises the configured error."""

    def __init__(self, outcome: str | Exception = CV_MARKDOWN) -> None:
        self.calls = 0
        self._outcome = outcome

    async def to_markdown(self, document: bytes, cv_format: CvFormat) -> str:  # noqa: ARG002 - the Protocol's signature
        self.calls += 1
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


class RecordingExtractor:
    """Records the markdown it got, and answers with the configured draft or error."""

    def __init__(self, outcome: ProfileDraft | Exception = DRAFT) -> None:
        self.received: list[str] = []
        self._outcome = outcome

    async def extract_profile(self, cv_markdown: str) -> ProfileDraft:
        self.received.append(cv_markdown)
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome
