"""A polite, read-only HTTP client for open-data APIs.

Rules it enforces on every request:

* robots.txt of the host is fetched (with our User-Agent) and obeyed; an
  unreachable robots.txt blocks the host, a missing one (404) allows it;
* a minimum interval between requests to the same host (default 1 s);
* 429 / 5xx answers are retried with exponential backoff, honouring Retry-After;
* responses are cached on disk (``data/cache/``, git-ignored) so a re-run does
  not hit the source again.

Only GET and SPARQL-over-POST (a read-only query, as the SPARQL protocol allows)
are ever sent. Transport, clock and sleep are injectable for tests.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

USER_AGENT = "boheme-scout/0.2 (read-only open-data research; https://github.com/simonecarduccii/boheme-scout)"


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    headers: dict[str, str]

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


class RobotsDisallowed(RuntimeError):
    """The URL is excluded by the host's robots.txt (or robots.txt is unreachable)."""


class FetchError(RuntimeError):
    """The source kept failing after all retries."""


Transport = Callable[[urllib.request.Request, float], Response]


def urllib_transport(request: urllib.request.Request, timeout: float) -> Response:  # pragma: no cover - real network
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return Response(response.status, response.read(), {k.lower(): v for k, v in response.headers.items()})
    except urllib.error.HTTPError as error:
        return Response(error.code, error.read() or b"", {k.lower(): v for k, v in (error.headers or {}).items()})


class PoliteClient:
    def __init__(
        self,
        *,
        cache_dir: Path | None = None,
        min_interval: float = 1.0,
        max_retries: int = 4,
        timeout: float = 120.0,
        user_agent: str = USER_AGENT,
        transport: Transport = urllib_transport,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cache_dir = cache_dir
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.timeout = timeout
        self.user_agent = user_agent
        self._transport = transport
        self._sleep = sleep
        self._clock = clock
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.requests_sent = 0
        self.cache_hits = 0

    # -- public API -----------------------------------------------------------------
    def get(self, url: str, *, accept: str = "application/json") -> Response:
        return self._request("GET", url, None, accept)

    def post_form(self, url: str, form: dict[str, str], *, accept: str = "application/json") -> Response:
        """Form-encoded POST, used only for SPARQL queries (read-only by protocol)."""
        return self._request("POST", url, urllib.parse.urlencode(form).encode("utf-8"), accept)

    def allowed(self, url: str) -> bool:
        parsed = urllib.parse.urlparse(url)
        host = f"{parsed.scheme}://{parsed.netloc}"
        if host not in self._robots:
            self._robots[host] = self._load_robots(host)
        parser = self._robots[host]
        return parser is not None and parser.can_fetch(self.user_agent, url)

    # -- internals ------------------------------------------------------------------
    def _load_robots(self, host: str) -> urllib.robotparser.RobotFileParser | None:
        request = urllib.request.Request(f"{host}/robots.txt", headers={"User-Agent": self.user_agent})
        self._wait(host)
        try:
            response = self._transport(request, 30.0)
        except (urllib.error.URLError, TimeoutError, OSError):
            return None
        parser = urllib.robotparser.RobotFileParser()
        if response.status in {404, 410}:
            parser.parse([])
        elif response.status == 200:
            parser.parse(response.body.decode("utf-8", errors="replace").splitlines())
        else:
            return None
        parser.modified()
        return parser

    def _cache_path(self, method: str, url: str, data: bytes | None) -> Path | None:
        if self.cache_dir is None:
            return None
        digest = hashlib.sha256(method.encode() + b"\n" + url.encode() + b"\n" + (data or b"")).hexdigest()
        return self.cache_dir / digest[:2] / f"{digest}.bin"

    def _wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            remaining = self.min_interval - (self._clock() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last[host] = self._clock()

    def _request(self, method: str, url: str, data: bytes | None, accept: str) -> Response:
        cache = self._cache_path(method, url, data)
        if cache is not None and cache.exists():
            self.cache_hits += 1
            return Response(200, cache.read_bytes(), {})
        if not self.allowed(url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")
        parsed = urllib.parse.urlparse(url)
        host = f"{parsed.scheme}://{parsed.netloc}"
        headers = {"User-Agent": self.user_agent, "Accept": accept}
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        delay = 2.0
        last_status = 0
        for _attempt in range(self.max_retries + 1):
            self._wait(host)
            request = urllib.request.Request(url, data=data, headers=headers, method=method)
            self.requests_sent += 1
            try:
                response = self._transport(request, self.timeout)
            except (urllib.error.URLError, TimeoutError, OSError):
                last_status = -1
            else:
                last_status = response.status
                if response.status == 200:
                    if cache is not None:
                        cache.parent.mkdir(parents=True, exist_ok=True)
                        cache.write_bytes(response.body)
                    return response
                if response.status not in {429, 500, 502, 503, 504}:
                    return response  # 404 and friends: not retryable, the caller decides
                retry_after = response.headers.get("retry-after", "")
                if retry_after.isdigit():
                    delay = max(delay, float(retry_after))
            self._sleep(delay)
            delay *= 2
        raise FetchError(f"{method} {url} failed after {self.max_retries + 1} attempts (last status {last_status})")
