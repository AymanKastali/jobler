"""Refusing a malformed request without quoting it back, since it may hold the Candidate's CV."""

from typing import Any

from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

# FastAPI's default answer repeats the refused value ("input") and the rule's settings ("ctx").
_ECHOING_KEYS = frozenset({"input", "ctx"})


async def refuse_without_echoing_input(_request: Request, error: Exception) -> JSONResponse:
    """A 422 that names each refused field and why, but never repeats what was sent."""
    # Starlette types every handler for any Exception; this one is registered for one kind only.
    if not isinstance(error, RequestValidationError):
        raise error
    refusals = [_without_echoed_values(refusal) for refusal in error.errors()]
    return JSONResponse({"detail": refusals}, status_code=status.HTTP_422_UNPROCESSABLE_CONTENT)


def _without_echoed_values(refusal: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in refusal.items() if key not in _ECHOING_KEYS}
