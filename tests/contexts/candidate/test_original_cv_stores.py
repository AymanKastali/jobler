"""The Original CV Stores: the contract on each, and the directory store's own file layout."""

import asyncio
from pathlib import Path

import pytest
from original_cv_store_contract import DOCX_CV, PDF_CV, OriginalCvStoreContract

from jobler.contexts.candidate.original_cv_store import (
    DirectoryOriginalCvStore,
    InMemoryOriginalCvStore,
)


class TestInMemoryOriginalCvStore(OriginalCvStoreContract):
    @pytest.fixture
    def original_cv_store(self) -> InMemoryOriginalCvStore:
        return InMemoryOriginalCvStore()


class TestDirectoryOriginalCvStore(OriginalCvStoreContract):
    @pytest.fixture
    def original_cv_store(self, tmp_path: Path) -> DirectoryOriginalCvStore:
        return DirectoryOriginalCvStore(tmp_path)


async def test_a_new_save_leaves_no_file_of_the_previous_version(tmp_path: Path) -> None:
    store = DirectoryOriginalCvStore(tmp_path)

    await store.save(PDF_CV)
    await store.save(DOCX_CV)

    pdf_files = await asyncio.to_thread(lambda: list(tmp_path.rglob("*.pdf")))
    assert not pdf_files


async def test_a_leftover_version_directory_does_not_break_saving(tmp_path: Path) -> None:
    (tmp_path / "original-cv" / "half-written").mkdir(parents=True)
    store = DirectoryOriginalCvStore(tmp_path)

    await store.save(DOCX_CV)

    assert await store.load() == DOCX_CV
