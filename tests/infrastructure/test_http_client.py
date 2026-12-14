"""Tests for the paced HTTP client: the only module that talks HTTP to a Source."""

import asyncio

import httpx
import pytest
import respx

from jobler.infrastructure.http_client import HttpFetchError, PacedHttpClient

URL = "https://source.test/jobs"
REQUESTS_PER_MINUTE = 30  # A 2-second gap between requests.


class FakeTime:
    """A clock and a sleep that record every wait and advance time instantly."""

    def __init__(self) -> None:
        self.now = 0.0
        self.waits: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds
        await asyncio.sleep(0)  # A sleep that never yields would hide races between callers.

    def clock(self) -> float:
        return self.now


@pytest.fixture
def fake_time() -> FakeTime:
    return FakeTime()


@pytest.fixture
def client(fake_time: FakeTime) -> PacedHttpClient:
    return PacedHttpClient(REQUESTS_PER_MINUTE, sleep=fake_time.sleep, clock=fake_time.clock)


async def test_fetch_json_returns_the_parsed_body_and_sends_the_params(
    respx_mock: respx.MockRouter, client: PacedHttpClient
) -> None:
    respx_mock.get(URL, params={"q": "python developer", "page": "1"}).respond(json={"jobs": []})

    body = await client.fetch_json(URL, {"q": "python developer", "page": 1})

    assert body == {"jobs": []}


async def test_the_first_request_does_not_wait(
    respx_mock: respx.MockRouter, client: PacedHttpClient, fake_time: FakeTime
) -> None:
    respx_mock.get(URL).respond(json={})

    await client.fetch_json(URL, {})

    assert fake_time.waits == []


async def test_a_second_request_waits_out_the_gap(
    respx_mock: respx.MockRouter, client: PacedHttpClient, fake_time: FakeTime
) -> None:
    respx_mock.get(URL).respond(json={})

    await client.fetch_json(URL, {})
    await client.fetch_json(URL, {})

    assert fake_time.waits == [2.0]


async def test_a_request_after_the_gap_has_passed_does_not_wait(
    respx_mock: respx.MockRouter, client: PacedHttpClient, fake_time: FakeTime
) -> None:
    respx_mock.get(URL).respond(json={})

    await client.fetch_json(URL, {})
    fake_time.now += 5
    await client.fetch_json(URL, {})

    assert fake_time.waits == []


async def test_a_429_is_retried_once_after_retry_after(
    respx_mock: respx.MockRouter, client: PacedHttpClient, fake_time: FakeTime
) -> None:
    respx_mock.get(URL).side_effect = [
        httpx.Response(429, headers={"Retry-After": "5"}),
        httpx.Response(200, json={"ok": True}),
    ]

    body = await client.fetch_json(URL, {})

    assert body == {"ok": True}
    assert 5.0 in fake_time.waits


@pytest.mark.parametrize("retry_after", ["600", None, "Wed, 21 Oct 2026 07:28:00 GMT"])
async def test_a_429_waits_at_most_60_seconds(
    respx_mock: respx.MockRouter,
    client: PacedHttpClient,
    fake_time: FakeTime,
    retry_after: str | None,
) -> None:
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    respx_mock.get(URL).side_effect = [
        httpx.Response(429, headers=headers),
        httpx.Response(200, json={}),
    ]

    await client.fetch_json(URL, {})

    assert 60.0 in fake_time.waits


async def test_a_retry_after_that_is_not_plain_digits_waits_the_longest(
    respx_mock: respx.MockRouter, client: PacedHttpClient, fake_time: FakeTime
) -> None:
    superscript_two = b"\xb2"  # Latin-1 "²", which Python counts as a digit but cannot parse.
    respx_mock.get(URL).side_effect = [
        httpx.Response(429, headers=[(b"Retry-After", superscript_two)]),
        httpx.Response(200, json={}),
    ]

    await client.fetch_json(URL, {})

    assert 60.0 in fake_time.waits


async def test_a_second_429_raises(respx_mock: respx.MockRouter, client: PacedHttpClient) -> None:
    respx_mock.get(URL).respond(429, headers={"Retry-After": "1"})

    with pytest.raises(HttpFetchError):
        await client.fetch_json(URL, {})


async def test_a_server_error_raises(respx_mock: respx.MockRouter, client: PacedHttpClient) -> None:
    respx_mock.get(URL).respond(500)

    with pytest.raises(HttpFetchError):
        await client.fetch_json(URL, {})


async def test_a_body_that_is_not_json_raises(
    respx_mock: respx.MockRouter, client: PacedHttpClient
) -> None:
    respx_mock.get(URL).respond(200, text="<html>")

    with pytest.raises(HttpFetchError):
        await client.fetch_json(URL, {})


async def test_a_connection_failure_raises(
    respx_mock: respx.MockRouter, client: PacedHttpClient
) -> None:
    respx_mock.get(URL).side_effect = httpx.ConnectError

    with pytest.raises(HttpFetchError):
        await client.fetch_json(URL, {})


async def test_concurrent_requests_are_still_spaced_by_the_gap(
    respx_mock: respx.MockRouter, client: PacedHttpClient, fake_time: FakeTime
) -> None:
    respx_mock.get(URL).respond(json={})

    await asyncio.gather(*(client.fetch_json(URL, {}) for _ in range(3)))

    assert fake_time.waits == [2.0, 2.0]


async def test_a_429_holds_back_the_next_request_even_after_the_fetch_failed(
    respx_mock: respx.MockRouter, client: PacedHttpClient, fake_time: FakeTime
) -> None:
    request_times: list[float] = []

    def record_and_answer(_request: httpx.Request) -> httpx.Response:
        request_times.append(fake_time.now)
        is_rate_limited = len(request_times) <= 2
        if is_rate_limited:
            return httpx.Response(429, headers={"Retry-After": "30"})
        return httpx.Response(200, json={})

    respx_mock.get(URL).side_effect = record_and_answer

    with pytest.raises(HttpFetchError):
        await client.fetch_json(URL, {})
    await client.fetch_json(URL, {})

    assert request_times == [0.0, 30.0, 60.0]
