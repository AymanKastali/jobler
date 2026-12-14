"""The behaviour every Original CV Store must have, run against each implementation."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

from jobler.contexts.candidate.original_cv import CvFormat, OriginalCv
from jobler.contexts.candidate.original_cv_store import OriginalCvStore

PDF_CV = OriginalCv(
    file_name="jane-doe.pdf",
    cv_format=CvFormat.PDF,
    document=b"%PDF-1.7 synthetic",
    sha256="a" * 64,
    uploaded_at=datetime(2026, 12, 1, 9, 30, tzinfo=UTC),
    markdown="# Jane Doe\n\nBackend Engineer",
)
DOCX_CV = OriginalCv(
    file_name="jane-doe.docx",
    cv_format=CvFormat.DOCX,
    document=b"PK synthetic docx",
    sha256="b" * 64,
    uploaded_at=datetime(2026, 12, 2, 10, 0, tzinfo=UTC),
    markdown="# Jane Doe\n\nSenior Backend Engineer",
)


# Overlapping saves interfere only when their steps interleave, so try several times.
CONCURRENT_SAVE_ROUNDS = 20
CONCURRENT_SAVES = 4


class OriginalCvStoreContract:
    """Subclass and provide an `original_cv_store` fixture to run these against a store."""

    async def test_an_empty_store_has_no_original_cv(
        self, original_cv_store: OriginalCvStore
    ) -> None:
        assert await original_cv_store.load() is None

    async def test_a_saved_original_cv_loads_back_unchanged(
        self, original_cv_store: OriginalCvStore
    ) -> None:
        await original_cv_store.save(PDF_CV)

        assert await original_cv_store.load() == PDF_CV

    async def test_a_new_save_replaces_the_previous_original_cv(
        self, original_cv_store: OriginalCvStore
    ) -> None:
        await original_cv_store.save(PDF_CV)
        await original_cv_store.save(DOCX_CV)

        assert await original_cv_store.load() == DOCX_CV

    async def test_concurrent_saves_leave_one_of_them_whole(
        self, original_cv_store: OriginalCvStore
    ) -> None:
        uploads = [replace(PDF_CV, file_name=f"cv-{n}.pdf") for n in range(CONCURRENT_SAVES)]

        for _ in range(CONCURRENT_SAVE_ROUNDS):
            await asyncio.gather(*(original_cv_store.save(upload) for upload in uploads))

            assert await original_cv_store.load() in uploads

    async def test_a_load_during_saves_sees_a_whole_original_cv(
        self, original_cv_store: OriginalCvStore
    ) -> None:
        await original_cv_store.save(PDF_CV)

        for _ in range(CONCURRENT_SAVE_ROUNDS):
            *_saves, loaded = await asyncio.gather(
                original_cv_store.save(DOCX_CV),
                original_cv_store.save(PDF_CV),
                original_cv_store.load(),
            )

            assert loaded in (PDF_CV, DOCX_CV)
