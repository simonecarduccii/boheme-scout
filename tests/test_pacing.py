"""Politeness rules: delays, page budgets, robots.txt."""

from __future__ import annotations

import random
from dataclasses import replace

import pytest

from agent.config import ScoutConfig
from agent.pacing import CrawlGuard, fetch_robots
from agent.policy import ScriptedPolicy

ALLOW_ALL = "User-agent: *\nAllow: /\n"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def make_guard(robots: str | None = ALLOW_ALL, **overrides) -> tuple[CrawlGuard, FakeClock]:
    clock = FakeClock()
    config = ScoutConfig(**{"delay_range": (2.0, 6.0), **overrides})
    guard = CrawlGuard(config, robots_fetcher=lambda url: robots, sleep=clock.sleep, clock=clock, rng=random.Random(7))
    return guard, clock


def test_random_delay_between_page_loads():
    guard, clock = make_guard()
    for i in range(6):
        assert guard.admit(f"https://a.example/{i}").allowed
    assert len(clock.sleeps) == 5  # no wait before the first load
    assert all(2.0 <= s <= 6.0 for s in clock.sleeps)
    assert len(set(clock.sleeps)) == 5  # randomized, not a fixed interval


def test_time_already_elapsed_counts_towards_the_delay():
    guard, clock = make_guard(delay_range=(2.0, 2.0))
    guard.admit("https://a.example/1")
    clock.now += 1.5
    guard.admit("https://a.example/2")
    assert clock.sleeps == [pytest.approx(0.5)]
    clock.now += 10
    guard.admit("https://a.example/3")
    assert clock.sleeps == [pytest.approx(0.5)]


def test_session_and_domain_page_limits():
    guard, _ = make_guard(session_page_limit=3, domain_page_limit=2)
    assert guard.admit("https://a.example/1").allowed
    assert guard.admit("https://a.example/2").allowed
    denied = guard.admit("https://a.example/3")
    assert not denied.allowed and "domain page limit" in denied.reason
    assert guard.admit("https://b.example/1").allowed
    denied = guard.admit("https://c.example/1")
    assert not denied.allowed and "session page limit" in denied.reason
    assert guard.pages_loaded == 3


def test_denied_pages_do_not_consume_budget_or_wait():
    guard, clock = make_guard(robots="User-agent: *\nDisallow: /private/\n")
    guard.admit("https://a.example/")
    assert not guard.admit("https://a.example/private/x").allowed
    assert guard.pages_loaded == 1 and clock.sleeps == []


@pytest.mark.parametrize(
    ("robots", "allowed"),
    [
        ("User-agent: *\nDisallow: /\n", False),
        ("User-agent: boheme-scout\nDisallow: /\n", False),
        ("User-agent: otherbot\nDisallow: /\n", True),
        ("", True),  # no robots.txt (404)
        (None, False),  # unreachable: be conservative
    ],
)
def test_robots_rules(robots, allowed):
    guard, _ = make_guard(robots=robots)
    assert guard.admit("https://a.example/artists/").allowed is allowed


def test_instagram_skips_robots_but_needs_opt_in():
    calls = []
    config = ScoutConfig(delay_range=(0, 0), allow_instagram=True)
    guard = CrawlGuard(config, robots_fetcher=lambda url: calls.append(url) or "")
    assert guard.admit("https://www.instagram.com/someone/").allowed
    assert calls == []
    closed = CrawlGuard(replace(config, allow_instagram=False), robots_fetcher=lambda url: "")
    assert not closed.admit("https://www.instagram.com/someone/").allowed


def test_non_http_urls_are_refused():
    guard, _ = make_guard()
    assert not guard.admit("file:///etc/passwd").allowed


def test_fetch_robots_over_http(sites):
    assert "Disallow: /private/" in fetch_robots(sites.web + "/robots.txt")
    assert fetch_robots(sites.web + "/missing/robots.txt") == ""
    assert fetch_robots("http://127.0.0.1:9/robots.txt", timeout=1) is None


def test_loop_respects_robots_on_the_live_fixture(sites, run_scout):
    policy = ScriptedPolicy([{"action": "navigate", "url": sites.web + "/private/drafts.html"}])
    result = run_scout(policy, "three photographers in Turin", sites.web + "/")
    assert result.trace[0]["status"] == "denied"
    assert "robots.txt" in result.trace[0]["detail"]
