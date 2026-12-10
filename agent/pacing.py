"""Polite crawling: robots.txt, page budgets and randomized delays."""

from __future__ import annotations

import random
import time
import urllib.error
import urllib.request
import urllib.robotparser
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlparse

from .config import ScoutConfig

RobotsFetcher = Callable[[str], "str | None"]


@dataclass(frozen=True)
class Decision:
    """Whether a page load may proceed, and why."""

    allowed: bool
    reason: str = "ok"


def fetch_robots(url: str, user_agent: str = "boheme-scout", timeout: float = 10.0) -> str | None:
    """Download robots.txt. Returns "" when absent (404) and None when unreachable."""
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body: bytes = response.read()
            return body.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        return "" if error.code in {404, 410} else None
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


class CrawlGuard:
    """Gatekeeper called before every page load.

    Enforces, in order: http(s) only, Instagram opt-in, robots.txt for
    non-Instagram hosts, a session page budget, a per-domain page budget, and a
    random wait between consecutive loads. Clock, sleep, RNG and robots fetcher
    are injectable so tests run instantly and deterministically.
    """

    def __init__(
        self,
        config: ScoutConfig,
        *,
        robots_fetcher: RobotsFetcher | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ) -> None:
        self.config = config
        self._fetch = robots_fetcher or (lambda url: fetch_robots(url, config.user_agent))
        self._sleep = sleep
        self._clock = clock
        self._rng = rng or random.Random()
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._last_load: float | None = None
        self.pages_per_domain: Counter[str] = Counter()
        self.waits: list[float] = []

    @property
    def pages_loaded(self) -> int:
        """Pages admitted so far in this session, across all domains."""
        return sum(self.pages_per_domain.values())

    def check(self, url: str) -> Decision:
        """Evaluate the rules without consuming budget or waiting."""
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return Decision(False, f"unsupported URL: {url}")
        host = parsed.netloc.lower()
        if self.config.is_instagram(host):
            if not self.config.allow_instagram:
                return Decision(False, "Instagram is disabled (opt in with allow_instagram)")
        elif not self._robots_allows(parsed.scheme, host, url):
            return Decision(False, f"disallowed by robots.txt: {url}")
        if self.pages_loaded >= self.config.session_page_limit:
            return Decision(False, f"session page limit ({self.config.session_page_limit}) reached")
        if self.pages_per_domain[host] >= self.config.domain_page_limit:
            return Decision(False, f"domain page limit ({self.config.domain_page_limit}) reached for {host}")
        return Decision(True)

    def admit(self, url: str) -> Decision:
        """Check ``url``; if allowed, wait the polite delay and count the load."""
        decision = self.check(url)
        if not decision.allowed:
            return decision
        low, high = self.config.delay_range
        if self._last_load is not None:
            target = self._rng.uniform(low, high)
            wait = max(0.0, target - (self._clock() - self._last_load))
            if wait > 0:
                self.waits.append(wait)
                self._sleep(wait)
        self._last_load = self._clock()
        self.pages_per_domain[urlparse(url).netloc.lower()] += 1
        return decision

    def _robots_allows(self, scheme: str, host: str, url: str) -> bool:
        if host not in self._robots:
            body = self._fetch(f"{scheme}://{host}/robots.txt")
            if body is None:
                self._robots[host] = None  # unreachable: be conservative
            else:
                parser = urllib.robotparser.RobotFileParser()
                parser.parse(body.splitlines())
                parser.modified()
                self._robots[host] = parser
        cached = self._robots[host]
        return cached is not None and cached.can_fetch(self.config.user_agent, url)
