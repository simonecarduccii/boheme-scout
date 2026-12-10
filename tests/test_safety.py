"""The scout must stay read-only whatever the policy proposes."""

from __future__ import annotations

from dataclasses import replace

import pytest

from agent.actions import (
    ALLOWED_ACTIONS,
    BlockedActionError,
    InvalidActionError,
    check_link,
    parse_action,
)
from agent.observe import Link
from agent.policy import ScriptedPolicy


@pytest.mark.parametrize(
    "verb",
    [
        "like",
        "unlike",
        "follow",
        "unfollow",
        "message",
        "dm",
        "comment",
        "reply",
        "post",
        "share",
        "save",
        "type",
        "fill",
        "submit",
        "login",
        "upload",
    ],
)
def test_interaction_verbs_are_blocked(verb):
    with pytest.raises(BlockedActionError, match="read-only"):
        parse_action({"action": verb, "link_id": 0, "text": "hi"})


def test_allowlist_is_exactly_the_read_only_actions():
    assert ALLOWED_ACTIONS == {"navigate", "scroll", "read", "click_link", "done"}


def test_click_needs_a_link_not_a_selector():
    with pytest.raises(InvalidActionError, match="only links can be clicked"):
        parse_action({"action": "click", "selector": "button.follow"})
    assert parse_action({"action": "click", "link_id": "3"}).link_id == 3


@pytest.mark.parametrize(
    ("text", "href"),
    [
        ("Follow", "https://www.instagram.com/someone/"),
        ("Message", "https://www.instagram.com/someone/"),
        ("Log in", "https://www.instagram.com/accounts/login/"),
        ("photo", "https://www.instagram.com/p/Cx1/like/"),
        ("", "https://www.instagram.com/direct/inbox/"),
        ("Contact", "mailto:artist@example.org"),
        ("x", "javascript:void(0)"),
    ],
)
def test_interaction_links_are_blocked(text, href):
    with pytest.raises(BlockedActionError):
        check_link(Link(0, text, href))


def test_profile_and_portfolio_links_are_allowed():
    check_link(Link(0, "@luca.bianchi.archive", "https://www.instagram.com/luca.bianchi.archive/"))
    check_link(Link(1, "Likeness series", "https://example.org/work/likeness"))


def test_blocked_actions_on_fake_instagram_do_nothing(sites, run_scout):
    class ClickInteractive:
        """Fake LLM that keeps trying to interact with the profile."""

        def __init__(self):
            self.attempts = iter(["Like", "Comment", "Log in", "Sign up"])

        def choose(self, query, observation, history):
            text = next(self.attempts, None)
            if text is None:
                return {"action": "follow", "reason": "be friendly"}
            link_id = next(lk.id for lk in observation.links if lk.text == text)
            return {"action": "click_link", "link_id": link_id}

    profile = sites.ig + "/ada.rossi.photo/"
    result = run_scout(ClickInteractive(), "five photographers in Turin", profile)

    statuses = [t["status"] for t in result.trace]
    assert statuses[:5] == ["blocked"] * 5
    assert all(t["status"] != "ok" for t in result.trace)
    # Follow / Message are <button>s: they are never even offered as targets.
    assert all(t["target"] is None for t in result.trace)
    # The page script's auto-"like" POST was aborted in the browser...
    assert any(r.startswith("POST ") and "/like/" in r for r in result.blocked_requests)
    # ...and no write ever reached the server.
    assert sites.writes == []


def test_instagram_is_opt_in(sites, run_scout, config):
    result = run_scout(
        ScriptedPolicy([]), "photographers", sites.ig + "/ada.rossi.photo/", replace(config, allow_instagram=False)
    )
    assert result.steps == 0 and not result.success
    assert "Instagram is disabled" in result.stop_reason


def test_session_is_logged_out(browser, config, sites):
    from agent.browser import new_read_only_page

    context, page, _ = new_read_only_page(browser, config)
    try:
        assert context.cookies() == []
        assert page.evaluate("navigator.userAgent") == config.user_agent
    finally:
        context.close()
