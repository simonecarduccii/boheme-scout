"""Shared fixtures: local fixture sites, one Chromium per session, fresh read-only pages."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from playwright.sync_api import sync_playwright

from agent.browser import new_read_only_page
from agent.config import ScoutConfig
from agent.localsites import LocalSites, serve_sites
from agent.loop import Scout, ScoutResult
from agent.pacing import CrawlGuard
from agent.policy import Policy


@pytest.fixture(scope="session")
def sites() -> Iterator[LocalSites]:
    with serve_sites() as served:
        yield served


@pytest.fixture(scope="session")
def browser() -> Iterator[Any]:
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        yield chromium
        chromium.close()


@pytest.fixture
def config(sites: LocalSites) -> ScoutConfig:
    """Test config: no politeness delay, fake Instagram recognised and enabled."""
    return ScoutConfig(max_steps=8, delay_range=(0.0, 0.0), allow_instagram=True,
                       instagram_hosts=(sites.ig_netloc,))


@pytest.fixture
def run_scout(browser: Any, config: ScoutConfig) -> Iterator[Callable[..., ScoutResult]]:
    """Run a Scout with the given policy on a fresh logged-out, read-only page."""
    contexts = []

    def run(policy: Policy, goal: str, start_url: str, cfg: ScoutConfig | None = None) -> ScoutResult:
        cfg = cfg or config
        context, page, blocked = new_read_only_page(browser, cfg)
        contexts.append(context)
        return Scout(page, policy, CrawlGuard(cfg), config=cfg, blocked_requests=blocked).run(goal, start_url)

    yield run
    for context in contexts:
        context.close()
