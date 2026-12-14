"""The Profile endpoints: draft a Profile from an uploaded CV, then save and read it."""

from fastapi import APIRouter, HTTPException, UploadFile, status

from jobler.contexts.candidate.cv_converter import UnreadableCv
from jobler.contexts.candidate.original_cv import CvUpload, UnsupportedCvFormat
from jobler.contexts.candidate.profile import Profile, ProfileDraft
from jobler.infrastructure.structured_llm import MAX_ATTEMPTS, LlmOutputInvalid, LlmUnavailable
from jobler.interfaces.api.dependencies import (
    ClockDependency,
    CvConverterDependency,
    OriginalCvStoreDependency,
    ProfileExtractorDependency,
    ProfileStoreDependency,
)
from jobler.workflows.profile import MAX_CV_CHARACTERS, CvTooLong, draft_profile_from_cv

_BYTES_PER_MIB = 1024 * 1024
MAX_CV_MIB = 10
MAX_CV_BYTES = MAX_CV_MIB * _BYTES_PER_MIB
_UPLOAD_CHUNK_BYTES = _BYTES_PER_MIB

_TOO_LARGE_DETAIL = f"The CV is larger than {MAX_CV_MIB} MiB."
_NO_PROFILE_DETAIL = "No Profile has been saved yet."

# What the Candidate is told for each failure, found by the error's family, so a narrower error
# gets its family's answer. No detail repeats the CV's text.
_ERROR_RESPONSES: dict[type[Exception], tuple[int, str]] = {
    UnsupportedCvFormat: (
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        "Only PDF and DOCX CVs are supported.",
    ),
    UnreadableCv: (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "This CV could not be read. Scanned CVs without a text layer are not supported yet.",
    ),
    CvTooLong: (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        (
            f"This CV is longer than {MAX_CV_CHARACTERS:,} characters, "
            "more than Jobler can read at once."
        ),
    ),
    LlmOutputInvalid: (
        status.HTTP_502_BAD_GATEWAY,
        f"The model's answer did not fit the Profile after {MAX_ATTEMPTS} attempts. Try again.",
    ),
    LlmUnavailable: (
        status.HTTP_503_SERVICE_UNAVAILABLE,
        "The model is unreachable. Check that Ollama is running and the model is pulled.",
    ),
}
_HANDLED_ERRORS = tuple(_ERROR_RESPONSES)

profile_router = APIRouter(prefix="/profile")


@profile_router.post("/cv")
async def draft_profile(
    cv: UploadFile,
    cv_converter: CvConverterDependency,
    original_cv_store: OriginalCvStoreDependency,
    profile_extractor: ProfileExtractorDependency,
    clock: ClockDependency,
) -> ProfileDraft:
    """Keep the uploaded CV as the Original CV and return the Profile Draft read from it.

    The saved Profile is not changed: the Candidate reviews the draft, then saves it.
    """
    document = await _read_within_limit(cv)
    upload = CvUpload(file_name=cv.filename or "", document=document)
    try:
        return await draft_profile_from_cv(
            upload, cv_converter, original_cv_store, profile_extractor, clock
        )
    except _HANDLED_ERRORS as error:
        status_code, detail = _response_for(error)
        raise HTTPException(status_code, detail) from error


def _response_for(error: Exception) -> tuple[int, str]:
    """The status and detail of the first family in _ERROR_RESPONSES the error belongs to."""
    for error_family, response in _ERROR_RESPONSES.items():
        if isinstance(error, error_family):
            return response
    message = f"no response is defined for {type(error).__name__}"
    raise LookupError(message)


async def _read_within_limit(cv: UploadFile) -> bytes:
    """The upload's bytes, read a chunk at a time and refused once past MAX_CV_BYTES."""
    document = bytearray()
    while chunk := await cv.read(_UPLOAD_CHUNK_BYTES):
        document += chunk
        is_too_large = len(document) > MAX_CV_BYTES
        if is_too_large:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, _TOO_LARGE_DETAIL)
    return bytes(document)


@profile_router.put("")
async def save_profile(profile: Profile, profile_store: ProfileStoreDependency) -> Profile:
    """Save the Candidate's Profile in place of any previous one."""
    await profile_store.save(profile)
    return profile


@profile_router.get("")
async def read_profile(profile_store: ProfileStoreDependency) -> Profile:
    """The saved Profile."""
    profile = await profile_store.load()
    if profile is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NO_PROFILE_DETAIL)
    return profile
