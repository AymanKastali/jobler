"""The paced HTTP client: fetches JSON at a steady pace, and the only module that imports httpx."""

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping

import httpx

_TIMEOUT_SECONDS = 10.0
_LONGEST_RETRY_WAIT_SECONDS = 60.0
_SECONDS_PER_MINUTE = 60


class HttpFetchError(Exception):
    """A URL could not be fetched and read as JSON."""


class PacedHttpClient:
    """Fetches JSON, keeping a steady gap between requests and retrying once when rate limited.

    Calls may run concurrently: they share one schedule, so a rate limit answered to one call
    holds back every call after it.
    """

    def __init__(
        self,
        max_requests_per_minute: int,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._gap_seconds = _SECONDS_PER_MINUTE / max_requests_per_minute
        self._sleep = sleep
        self._clock = clock
        self._next_request_may_start_at = clock()
        self._schedule_lock = asyncio.Lock()

    async def fetch_json(self, url: str, params: Mapping[str, str | int]) -> object:
        """Return the parsed JSON body, or raise HttpFetchError for any failure."""
        response = await self._paced_get(url, params)
        if _is_rate_limited(response):
            response = await self._paced_get(url, params)
        _refuse_unsuccessful(response)
        return _parsed_json(response)

    async def _paced_get(self, url: str, params: Mapping[str, str | int]) -> httpx.Response:
        await self._wait_for_turn()
        response = await _get(url, params)
        if _is_rate_limited(response):
            self._hold_back_requests_for(_retry_wait_seconds(response))
        return response

    async def _wait_for_turn(self) -> None:
        """Wait until the next request may start, then claim that turn and schedule the next."""
        async with self._schedule_lock:
            # A rate limit answered while this call slept moves its turn later, so check again.
            seconds_until_turn = self._next_request_may_start_at - self._clock()
            while seconds_until_turn > 0:
                await self._sleep(seconds_until_turn)
                seconds_until_turn = self._next_request_may_start_at - self._clock()
            self._next_request_may_start_at = self._clock() + self._gap_seconds

    def _hold_back_requests_for(self, seconds: float) -> None:
        held_back_until = self._clock() + seconds
        self._next_request_may_start_at = max(self._next_request_may_start_at, held_back_until)


async def _get(url: str, params: Mapping[str, str | int]) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            return await client.get(url, params=params)
    except httpx.HTTPError as error:
        message = f"could not reach {url}"
        raise HttpFetchError(message) from error


def _is_rate_limited(response: httpx.Response) -> bool:
    return response.status_code == httpx.codes.TOO_MANY_REQUESTS


def _retry_wait_seconds(response: httpx.Response) -> float:
    # Retry-After may also be an HTTP date; anything but whole seconds waits the longest.
    retry_after = response.headers.get("Retry-After", "")
    if not retry_after.isdecimal():
        return _LONGEST_RETRY_WAIT_SECONDS
    return min(float(retry_after), _LONGEST_RETRY_WAIT_SECONDS)


def _refuse_unsuccessful(response: httpx.Response) -> None:
    if not response.is_success:
        message = f"{response.url} answered {response.status_code}"
        raise HttpFetchError(message)


def _parsed_json(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError as error:
        message = f"{response.url} did not answer with JSON"
        raise HttpFetchError(message) from error
