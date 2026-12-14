"""Drafting a Profile from an uploaded CV.

The upload is recognised, converted to markdown and checked before anything is kept. The Original
CV is kept before the LLM reads it, so a failed extraction can be retried without a new upload.
"""

import hashlib
import re

from jobler.contexts.candidate.cv_converter import CvConverter, UnreadableCv
from jobler.contexts.candidate.original_cv import CvUpload, OriginalCv, recognise_cv_format
from jobler.contexts.candidate.original_cv_store import OriginalCvStore
from jobler.contexts.candidate.profile import ProfileDraft
from jobler.contexts.candidate.profile_extractor import ProfileExtractor
from jobler.workflows.clock import Clock

# About ten pages of CV: more than the model's context holds beside the prompt and its answer.
MAX_CV_CHARACTERS = 40_000

_WORD_CHARACTER = re.compile(r"\w")
# Docling marks each picture with a comment such as `<!-- image -->`, which holds no CV text.
_MARKDOWN_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


class CvTooLong(Exception):
    """The CV's text is longer than MAX_CV_CHARACTERS."""


async def draft_profile_from_cv(
    upload: CvUpload,
    cv_converter: CvConverter,
    original_cv_store: OriginalCvStore,
    profile_extractor: ProfileExtractor,
    clock: Clock,
) -> ProfileDraft:
    """The Profile Draft read from the uploaded CV, which is kept as the Original CV."""
    cv_format = recognise_cv_format(upload.document)
    markdown = await cv_converter.to_markdown(upload.document, cv_format)
    _refuse_unusable(markdown)
    document_sha256 = hashlib.sha256(upload.document).hexdigest()
    original_cv = OriginalCv(
        file_name=upload.file_name,
        cv_format=cv_format,
        document=upload.document,
        sha256=document_sha256,
        uploaded_at=clock(),
        markdown=markdown,
    )
    await original_cv_store.save(original_cv)
    return await profile_extractor.extract_profile(markdown)


def _refuse_unusable(markdown: str) -> None:
    """Refuse markdown with no words in it (a scan without text), or too long to read at once."""
    readable_text = _MARKDOWN_COMMENT.sub("", markdown)
    has_words = _WORD_CHARACTER.search(readable_text) is not None
    if not has_words:
        message = "no text could be read from the CV"
        raise UnreadableCv(message)
    is_too_long = len(markdown) > MAX_CV_CHARACTERS
    if is_too_long:
        message = f"the CV is longer than {MAX_CV_CHARACTERS} characters"
        raise CvTooLong(message)
