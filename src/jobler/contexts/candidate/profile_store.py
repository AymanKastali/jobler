"""Where the Profile is kept: one per Candidate, each save replacing the last."""

from typing import Protocol

from jobler.contexts.candidate.profile import Profile


class ProfileStore(Protocol):
    """Keeps the Candidate's one Profile."""

    async def load(self) -> Profile | None:
        """The saved Profile, or None before the first save."""
        ...

    async def save(self, profile: Profile) -> None:
        """Keep this Profile in place of any previous one."""
        ...


class InMemoryProfileStore:
    """Keeps the Profile in memory, for tests."""

    def __init__(self) -> None:
        self._profile: Profile | None = None

    async def load(self) -> Profile | None:
        return self._profile

    async def save(self, profile: Profile) -> None:
        self._profile = profile
