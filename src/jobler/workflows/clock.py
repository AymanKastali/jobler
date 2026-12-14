"""The clock the workflows read the time from, passed in so tests can fix it."""

from collections.abc import Callable
from datetime import datetime

# Returns the current time as an aware UTC datetime.
type Clock = Callable[[], datetime]
