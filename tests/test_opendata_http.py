"""PoliteClient: robots.txt, pacing, retries and cache, with a fake transport (no network)."""

from __future__ import annotations

import urllib.error
import urllib.request
from pathlib import Path

import pytest

from agent.opendata.http import FetchError, PoliteClient, Response, RobotsDisallowed


class FakeTransport:
    def __init__(self, routes: dict[str, list[Response] | Exception]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str, bytes | None, dict[str, str]]] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> Response:
        url = request.full_url
        self.calls.append((request.get_method(), url, request.data, dict(request.header_items())))  # type: ignore[arg-type]
        route = self.routes.get(url.split("?")[0])
        if isinstance(route, Exception):
            raise route
        if not route:
            return Response(404, b"", {})
        return route.pop(0) if len(route) > 1 else route[0]


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def make(routes: dict[str, list[Response] | Exception], **kwargs: object) -> tuple[PoliteClient, FakeTransport, Clock]:
    transport, clock = FakeTransport(routes), Clock()
    client = PoliteClient(transport=transport, sleep=clock.sleep, clock=clock.time, **kwargs)  # type: ignore[arg-type]
    return client, transport, clock


def test_robots_disallow_blocks_before_any_request() -> None:
    client, transport, _ = make(
        {"https://q.example/robots.txt": [Response(200, b"User-agent: *\nDisallow: /sparql", {})]}
    )
    with pytest.raises(RobotsDisallowed):
        client.get("https://q.example/sparql")
    assert [c[1] for c in transport.calls] == ["https://q.example/robots.txt"]


def test_missing_robots_allows_and_unreachable_robots_blocks() -> None:
    client, _, _ = make({"https://ok.example/data": [Response(200, b"{}", {})]})
    assert client.get("https://ok.example/data").json() == {}
    client2, _, _ = make({"https://down.example/robots.txt": urllib.error.URLError("down")})
    assert not client2.allowed("https://down.example/x")
    client3, _, _ = make({"https://odd.example/robots.txt": [Response(403, b"", {})]})
    assert not client3.allowed("https://odd.example/x")


def test_user_agent_and_post_form_are_sent() -> None:
    client, transport, _ = make({"https://s.example/q": [Response(200, b'{"a": 1}', {})]})
    assert client.post_form("https://s.example/q", {"query": "SELECT 1"}).json() == {"a": 1}
    method, _, data, headers = transport.calls[-1]
    assert method == "POST" and data == b"query=SELECT+1"
    assert headers["User-agent"].startswith("boheme-scout/")


def test_min_interval_between_requests_to_same_host() -> None:
    client, _, clock = make({"https://h.example/a": [Response(200, b"1", {})]}, min_interval=2.0)
    client.get("https://h.example/a")
    client.get("https://h.example/a")
    assert clock.sleeps and all(s <= 2.0 for s in clock.sleeps)
    assert sum(clock.sleeps) >= 2.0


def test_retries_on_429_honouring_retry_after_then_succeeds() -> None:
    client, _, clock = make(
        {"https://r.example/x": [Response(429, b"", {"retry-after": "7"}), Response(200, b"ok", {})]}, min_interval=0
    )
    assert client.get("https://r.example/x").body == b"ok"
    assert 7.0 in clock.sleeps


def test_gives_up_after_max_retries_and_on_network_errors() -> None:
    client, _, _ = make({"https://r.example/x": [Response(503, b"", {})]}, max_retries=2, min_interval=0)
    with pytest.raises(FetchError):
        client.get("https://r.example/x")
    client2, _, _ = make(
        {"https://r.example/robots.txt": [Response(404, b"", {})], "https://r.example/y": OSError("x")}
    )
    client2.max_retries = 1
    with pytest.raises(FetchError):
        client2.get("https://r.example/y")


def test_non_retryable_status_is_returned() -> None:
    client, _, _ = make({}, min_interval=0)
    assert client.get("https://n.example/missing").status == 404


def test_disk_cache_avoids_second_request(tmp_path: Path) -> None:
    client, transport, _ = make({"https://c.example/x": [Response(200, b"cached", {})]}, cache_dir=tmp_path)
    client.get("https://c.example/x")
    sent = len(transport.calls)
    assert client.get("https://c.example/x").body == b"cached"
    assert len(transport.calls) == sent and client.cache_hits == 1
