"""The API's Profile endpoints, run against fakes: no Docling, no LLM, no Postgres."""

import pytest
from candidate_fakes import DRAFT, FakeConverter, RecordingExtractor
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from synthetic_cv import SYNTHETIC_CV_LINES, build_docx

from jobler.contexts.candidate.cv_converter import UnreadableCv
from jobler.contexts.candidate.original_cv_store import InMemoryOriginalCvStore
from jobler.contexts.candidate.profile_store import InMemoryProfileStore
from jobler.infrastructure.structured_llm import LlmOutputInvalid, LlmUnavailable
from jobler.interfaces.api.dependencies import (
    get_cv_converter,
    get_original_cv_store,
    get_profile_extractor,
    get_profile_store,
)
from jobler.interfaces.api.profile_routes import MAX_CV_BYTES, profile_router
from jobler.interfaces.api.validation_errors import refuse_without_echoing_input

DOCX_FILE = ("cv.docx", build_docx(SYNTHETIC_CV_LINES), "application/octet-stream")
SAVED_PROFILE = {"title": "Backend Engineer", "skills": ["Python"]}

UNREADABLE_DETAIL = (
    "This CV could not be read. Scanned CVs without a text layer are not supported yet."
)
TOO_LONG_DETAIL = "This CV is longer than 40,000 characters, more than Jobler can read at once."
UNSUPPORTED_DETAIL = "Only PDF and DOCX CVs are supported."
LLM_OUTPUT_INVALID_DETAIL = (
    "The model's answer did not fit the Profile after 3 attempts. Try again."
)
LLM_UNAVAILABLE_DETAIL = (
    "The model is unreachable. Check that Ollama is running and the model is pulled."
)


def client_with(
    converter: FakeConverter | None = None, extractor: RecordingExtractor | None = None
) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, refuse_without_echoing_input)
    app.include_router(profile_router)
    original_cv_store = InMemoryOriginalCvStore()
    profile_store = InMemoryProfileStore()
    app.dependency_overrides[get_cv_converter] = lambda: converter or FakeConverter()
    app.dependency_overrides[get_original_cv_store] = lambda: original_cv_store
    app.dependency_overrides[get_profile_extractor] = lambda: extractor or RecordingExtractor()
    app.dependency_overrides[get_profile_store] = lambda: profile_store
    return TestClient(app)


@pytest.fixture
def client() -> TestClient:
    return client_with()


def test_an_uploaded_cv_returns_its_draft(client: TestClient) -> None:
    response = client.post("/profile/cv", files={"cv": DOCX_FILE})

    assert response.status_code == 200
    assert response.json() == DRAFT.model_dump(mode="json")


def test_an_uploaded_cv_does_not_change_the_saved_profile(client: TestClient) -> None:
    saved = client.put("/profile", json=SAVED_PROFILE).json()

    client.post("/profile/cv", files={"cv": DOCX_FILE})

    assert client.get("/profile").json() == saved


def test_a_cv_over_10_mib_is_refused(client: TestClient) -> None:
    oversized_pdf = b"%PDF-" + b"0" * MAX_CV_BYTES

    response = client.post("/profile/cv", files={"cv": ("cv.pdf", oversized_pdf)})

    assert response.status_code == 413
    assert response.json() == {"detail": "The CV is larger than 10 MiB."}


def test_a_file_without_a_name_is_refused_as_missing(client: TestClient) -> None:
    # The multipart parser reads a part with no file name as a plain field, not as a file.
    response = client.post("/profile/cv", files={"cv": ("", b"")})

    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "missing"


def test_a_refused_field_never_echoes_what_was_sent(client: TestClient) -> None:
    # A part with no file name arrives as text, which FastAPI would quote back as the "input".
    cv_sent_as_text = {"cv": "SECRET CV TEXT"}
    other_file = {"other": ("other.txt", b"")}

    response = client.post("/profile/cv", data=cv_sent_as_text, files=other_file)

    assert response.status_code == 422
    assert "SECRET" not in response.text


def test_a_refused_profile_never_echoes_its_fields(client: TestClient) -> None:
    response = client.put("/profile", json={"title": "SECRET" * 100})

    assert response.status_code == 422
    assert "SECRET" not in response.text


def test_a_narrower_llm_failure_maps_to_its_family_status() -> None:
    class ModelNotPulled(LlmUnavailable):
        pass

    client = client_with(extractor=RecordingExtractor(ModelNotPulled("not pulled")))

    response = client.post("/profile/cv", files={"cv": DOCX_FILE})

    assert response.status_code == 503
    assert response.json() == {"detail": LLM_UNAVAILABLE_DETAIL}


def test_an_empty_file_is_refused_as_unsupported(client: TestClient) -> None:
    response = client.post("/profile/cv", files={"cv": ("cv.pdf", b"")})

    assert response.status_code == 415
    assert response.json() == {"detail": UNSUPPORTED_DETAIL}


def test_a_text_file_is_refused_as_unsupported(client: TestClient) -> None:
    response = client.post("/profile/cv", files={"cv": ("cv.txt", b"Jane Doe, Backend Engineer")})

    assert response.status_code == 415
    assert response.json() == {"detail": UNSUPPORTED_DETAIL}


@pytest.mark.parametrize(
    ("markdown_or_error", "detail"),
    [(UnreadableCv("unreadable"), UNREADABLE_DETAIL), ("x" * 40_001, TOO_LONG_DETAIL)],
    ids=["unreadable", "too long"],
)
def test_an_unreadable_or_too_long_cv_is_refused(
    markdown_or_error: str | Exception, detail: str
) -> None:
    client = client_with(converter=FakeConverter(markdown_or_error))

    response = client.post("/profile/cv", files={"cv": DOCX_FILE})

    assert response.status_code == 422
    assert response.json() == {"detail": detail}


@pytest.mark.parametrize(
    ("error", "status", "detail"),
    [
        (LlmOutputInvalid("no fit"), 502, LLM_OUTPUT_INVALID_DETAIL),
        (LlmUnavailable("down"), 503, LLM_UNAVAILABLE_DETAIL),
    ],
    ids=["invalid output", "unavailable"],
)
def test_an_llm_failure_maps_to_its_status(error: Exception, status: int, detail: str) -> None:
    client = client_with(extractor=RecordingExtractor(error))

    response = client.post("/profile/cv", files={"cv": DOCX_FILE})

    assert response.status_code == status
    assert response.json() == {"detail": detail}


def test_no_error_detail_echoes_the_cv() -> None:
    client = client_with(converter=FakeConverter(UnreadableCv("SECRET in the CV text")))
    secret_docx = ("cv.docx", build_docx(["SECRET"]), "application/octet-stream")

    response = client.post("/profile/cv", files={"cv": secret_docx})

    assert "SECRET" not in response.text


def test_a_saved_profile_reads_back(client: TestClient) -> None:
    put_response = client.put("/profile", json=SAVED_PROFILE)
    get_response = client.get("/profile")

    assert put_response.status_code == 200
    assert get_response.status_code == 200
    assert get_response.json() == put_response.json()
    assert get_response.json()["title"] == "Backend Engineer"


def test_a_profile_without_a_title_is_refused(client: TestClient) -> None:
    response = client.put("/profile", json={"title": ""})

    assert response.status_code == 422


def test_reading_before_any_save_is_not_found(client: TestClient) -> None:
    response = client.get("/profile")

    assert response.status_code == 404
    assert response.json() == {"detail": "No Profile has been saved yet."}
