"""Where the Original CV is kept: one per Candidate, each save replacing the last.

The directory store writes each save to a fresh version directory under `<data_dir>/original-cv/`,
then moves the `current` symlink onto it in one atomic step. A save that crashes part-way leaves
`current` on the previous version, and the next save removes what it left behind. Saves and loads
take turns, so overlapping uploads never remove each other's files.
"""

import asyncio
import json
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Protocol

from jobler.contexts.candidate.original_cv import CvFormat, OriginalCv

_STORE_DIRECTORY_NAME = "original-cv"
_CURRENT_LINK_NAME = "current"
_FILE_STEM = "original-cv"
_MARKDOWN_FILE_NAME = f"{_FILE_STEM}.md"
_DETAILS_FILE_NAME = f"{_FILE_STEM}.json"


class OriginalCvStore(Protocol):
    """Keeps the Candidate's one Original CV."""

    async def save(self, original_cv: OriginalCv) -> None:
        """Keep this Original CV in place of any previous one."""
        ...

    async def load(self) -> OriginalCv | None:
        """The kept Original CV, or None before the first save."""
        ...


class InMemoryOriginalCvStore:
    """Keeps the Original CV in memory, for tests."""

    def __init__(self) -> None:
        self._original_cv: OriginalCv | None = None

    async def save(self, original_cv: OriginalCv) -> None:
        self._original_cv = original_cv

    async def load(self) -> OriginalCv | None:
        return self._original_cv


class DirectoryOriginalCvStore:
    """Keeps the Original CV as files under the data directory, swapped in atomically."""

    def __init__(self, data_dir: Path) -> None:
        self._store_directory = data_dir / _STORE_DIRECTORY_NAME
        self._one_at_a_time = asyncio.Lock()

    async def save(self, original_cv: OriginalCv) -> None:
        async with self._one_at_a_time:
            await asyncio.to_thread(self._save, original_cv)

    async def load(self) -> OriginalCv | None:
        async with self._one_at_a_time:
            return await asyncio.to_thread(self._load)

    def _save(self, original_cv: OriginalCv) -> None:
        version_name = uuid.uuid4().hex
        _write_version(self._store_directory / version_name, original_cv)
        self._point_current_at(version_name)
        self._remove_all_but(version_name)

    def _point_current_at(self, version_name: str) -> None:
        # A rename is atomic on one filesystem, so `current` always names a whole version.
        new_link = self._store_directory / f"{_CURRENT_LINK_NAME}.{version_name}"
        new_link.symlink_to(version_name, target_is_directory=True)
        new_link.replace(self._store_directory / _CURRENT_LINK_NAME)

    def _remove_all_but(self, version_name: str) -> None:
        """Remove every earlier version and anything a crashed save left behind."""
        kept_names = {version_name, _CURRENT_LINK_NAME}
        for entry in self._store_directory.iterdir():
            if entry.name in kept_names:
                continue
            is_version_directory = entry.is_dir() and not entry.is_symlink()
            if is_version_directory:
                shutil.rmtree(entry)
            else:
                entry.unlink()

    def _load(self) -> OriginalCv | None:
        current_version = self._store_directory / _CURRENT_LINK_NAME
        if not current_version.exists():
            return None
        return _read_version(current_version)


def _write_version(version_directory: Path, original_cv: OriginalCv) -> None:
    version_directory.mkdir(parents=True)
    document_path = version_directory / _document_file_name(original_cv.cv_format)
    document_path.write_bytes(original_cv.document)
    (version_directory / _MARKDOWN_FILE_NAME).write_text(original_cv.markdown, encoding="utf-8")
    details = {
        "file_name": original_cv.file_name,
        "cv_format": original_cv.cv_format,
        "sha256": original_cv.sha256,
        "uploaded_at": original_cv.uploaded_at.isoformat(),
    }
    (version_directory / _DETAILS_FILE_NAME).write_text(json.dumps(details), encoding="utf-8")


def _read_version(version_directory: Path) -> OriginalCv:
    details_text = (version_directory / _DETAILS_FILE_NAME).read_text(encoding="utf-8")
    details = json.loads(details_text)
    cv_format = CvFormat(details["cv_format"])
    document = (version_directory / _document_file_name(cv_format)).read_bytes()
    markdown = (version_directory / _MARKDOWN_FILE_NAME).read_text(encoding="utf-8")
    return OriginalCv(
        file_name=details["file_name"],
        cv_format=cv_format,
        document=document,
        sha256=details["sha256"],
        uploaded_at=datetime.fromisoformat(details["uploaded_at"]),
        markdown=markdown,
    )


def _document_file_name(cv_format: CvFormat) -> str:
    return f"{_FILE_STEM}.{cv_format}"
