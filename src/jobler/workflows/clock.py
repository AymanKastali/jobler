"""The clock the workflows read the time from, passed in so tests can fix it."""

from collections.abc import Callable
from datetime import UTC, datetime

# Returns the current time as an aware UTC datetime.
type Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """The real clock: the current time in UTC."""
    return datetime.now(UTC)
