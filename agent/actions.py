"""Read-only action allowlist, validation and execution.

The policy (LLM or heuristic) only *proposes* actions. Everything it proposes
passes through :func:`parse_action` and :func:`check_link` before touching the
browser, so a confused or prompt-injected model cannot like, follow, message,
comment, type or submit anything. Link "clicks" are executed as plain GET
navigations to the link's ``href``: no DOM event is ever dispatched.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from .observe import Link, Observation

ALLOWED_ACTIONS = frozenset({"navigate", "scroll", "read", "click_link", "done"})
FORBIDDEN_ACTIONS = frozenset(
    {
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
        "press",
    }
)
_ALIASES = {"click": "click_link", "click-link": "click_link", "goto": "navigate", "finish": "done"}

# Links whose label or target would perform (or lead to) an account interaction.
_INTERACTIVE_TEXT = re.compile(
    r"\b(follow|unfollow|like|unlike|message|send|comment|reply|share|save|"
    r"log ?in|sign ?up|subscribe)\b",
    re.IGNORECASE,
)
_INTERACTIVE_HREF = re.compile(
    r"/(accounts|direct|login|signup|challenge|api)/|/(like|follow|comment|share|save)/?(\?|$)",
    re.IGNORECASE,
)


class ActionError(Exception):
    """Base class for rejected actions."""

    status = "error"


class InvalidActionError(ActionError):
    """The proposed action is malformed (unknown kind, missing target...)."""

    status = "invalid"


class BlockedActionError(ActionError):
    """The proposed action is well formed but violates the read-only rules."""

    status = "blocked"


@dataclass(frozen=True)
class Action:
    """A validated action."""

    kind: str
    url: str | None = None
    link_id: int | None = None
    reason: str = ""


def parse_action(raw: Mapping[str, Any]) -> Action:
    """Validate a raw policy proposal against the allowlist."""
    if not isinstance(raw, Mapping):
        raise InvalidActionError(f"action must be an object, got {type(raw).__name__}")
    kind = str(raw.get("action", "")).strip().lower()
    kind = _ALIASES.get(kind, kind)
    reason = str(raw.get("reason", ""))
    if kind in FORBIDDEN_ACTIONS:
        raise BlockedActionError(f"'{kind}' is not allowed: the scout is read-only")
    if kind not in ALLOWED_ACTIONS:
        raise InvalidActionError(f"unknown action '{kind or raw}'")
    if kind == "navigate":
        url = raw.get("url")
        if not isinstance(url, str) or urlparse(url).scheme not in {"http", "https"}:
            raise InvalidActionError("navigate needs an http(s) 'url'")
        return Action(kind, url=url, reason=reason)
    if kind == "click_link":
        try:
            link_id = int(raw["link_id"])
        except (KeyError, TypeError, ValueError):
            raise InvalidActionError("click_link needs an integer 'link_id' (only links can be clicked)") from None
        return Action(kind, link_id=link_id, reason=reason)
    return Action(kind, reason=reason)


def check_link(link: Link) -> None:
    """Raise BlockedActionError if following ``link`` could interact with an account."""
    scheme = urlparse(link.href).scheme
    if scheme not in {"http", "https"}:
        raise BlockedActionError(f"'{scheme}:' links are not followed")
    if _INTERACTIVE_TEXT.search(link.text) or _INTERACTIVE_HREF.search(link.href):
        raise BlockedActionError(f"interaction link blocked: '{link.text}' -> {link.href}")


def resolve_target(action: Action, observation: Observation) -> str | None:
    """Return the URL an action will load, or None for in-page actions."""
    if action.kind == "navigate":
        return action.url
    if action.kind == "click_link":
        link = observation.link(action.link_id)  # type: ignore[arg-type]
        if link is None:
            raise InvalidActionError(f"no link with id {action.link_id} on this page")
        check_link(link)
        return link.href
    return None


def execute(page: Any, action: Action, target: str | None) -> None:
    """Perform an already-validated action on a Playwright sync page."""
    if target is not None:
        page.goto(target, wait_until="domcontentloaded")
    elif action.kind == "scroll":
        page.mouse.wheel(0, 800)
    # "read" and "done" only trigger a fresh observation.


def install_read_only_guard(context: Any, blocked: list[str]) -> None:
    """Abort every non-GET/HEAD request issued by any page in ``context``.

    This catches side effects that do not go through the policy at all, e.g. a
    page script that fires a POST on load. Aborted requests are appended to
    ``blocked`` for the trace.
    """

    def handle(route: Any) -> None:
        request = route.request
        if request.method in {"GET", "HEAD"}:
            route.continue_()
        else:
            blocked.append(f"{request.method} {request.url}")
            route.abort()

    context.route("**/*", handle)
