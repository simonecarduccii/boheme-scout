"""Create logged-out, read-only Playwright sessions."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from playwright.sync_api import sync_playwright

from .actions import install_read_only_guard
from .config import ScoutConfig


def new_read_only_page(browser: Any, config: ScoutConfig) -> tuple[Any, Any, list[str]]:
    """Open a fresh context (no cookies, no stored login) with the read-only guard.

    Returns ``(context, page, blocked_requests)``.
    """
    context = browser.new_context(user_agent=config.user_agent, storage_state=None, accept_downloads=False)
    blocked: list[str] = []
    install_read_only_guard(context, blocked)
    return context, context.new_page(), blocked


@contextmanager
def read_only_session(config: ScoutConfig, headless: bool = True) -> Iterator[tuple[Any, list[str]]]:
    """Launch Chromium and yield ``(page, blocked_requests)``; always cleans up."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless)
        try:
            context, page, blocked = new_read_only_page(browser, config)
            try:
                yield page, blocked
            finally:
                context.close()
        finally:
            browser.close()
