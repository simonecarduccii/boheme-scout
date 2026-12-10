"""Policies propose the next browser action. They never touch the browser."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Protocol
from urllib.parse import urldefrag

from .actions import ActionError, check_link
from .llm import LLMError, OllamaClient
from .observe import Link, Observation
from .query import ScoutQuery

RawAction = dict[str, Any]

# Link words that usually lead to artist information.
_SCOUTING_WORDS = ("artist", "portfolio", "exhibition", "mostra", "show", "profile", "about", "work")


class Policy(Protocol):
    """Proposes the next raw action; the loop validates it before anything runs."""

    def choose(self, query: ScoutQuery, observation: Observation, history: list[dict[str, Any]]) -> RawAction: ...


class ScriptedPolicy:
    """Replays a fixed list of actions, then says ``done``. Used as the fake LLM in tests."""

    def __init__(self, actions: Iterable[RawAction]) -> None:
        self._actions = iter(actions)

    def choose(self, query: ScoutQuery, observation: Observation, history: list[dict[str, Any]]) -> RawAction:
        """Next scripted action, or ``done`` once the script is exhausted."""
        return next(self._actions, {"action": "done", "reason": "script exhausted"})


class HeuristicPolicy:
    """Best-first crawl over discovered links, ranked by overlap with the goal.

    A deterministic, offline baseline: it keeps a frontier of every safe link
    seen so far and always opens the highest-ranked unvisited one.
    """

    def __init__(self) -> None:
        self._frontier: dict[str, tuple[float, int]] = {}
        self._visited: set[str] = set()
        self._order = 0

    def choose(self, query: ScoutQuery, observation: Observation, history: list[dict[str, Any]]) -> RawAction:
        """Add this page's links to the frontier and open the best unvisited one."""
        self.update(query, observation)
        return self.pop(observation)

    def update(self, query: ScoutQuery, observation: Observation) -> None:
        """Mark the current page visited and add its safe, unseen links to the frontier."""
        self._visited.add(urldefrag(observation.url).url)
        keywords = query.keywords
        for link in observation.links:
            url = urldefrag(link.href).url
            if url in self._visited or url in self._frontier or not self._safe(link):
                continue
            self._order += 1
            self._frontier[url] = (self._rank(link.text + " " + url, keywords), -self._order)

    def mark_visited(self, url: str) -> None:
        """Record ``url`` as opened (fragment ignored) and drop it from the frontier."""
        url = urldefrag(url).url
        self._visited.add(url)
        self._frontier.pop(url, None)

    def is_visited(self, url: str) -> bool:
        """Whether ``url`` (fragment ignored) has already been opened."""
        return urldefrag(url).url in self._visited

    def has_unvisited(self) -> bool:
        """Whether the frontier still holds a safe link that was never opened."""
        return bool(self._frontier)

    def pop(self, observation: Observation) -> RawAction:
        """Open the best-ranked unvisited link, or ``done`` when none is left."""
        if not self._frontier:
            return {"action": "done", "reason": "no unvisited links left"}
        best = max(self._frontier, key=self._frontier.__getitem__)
        self.mark_visited(best)
        on_page = next((lk for lk in observation.links if urldefrag(lk.href).url == best), None)
        if on_page is not None:
            return {"action": "click_link", "link_id": on_page.id, "reason": "best-ranked link"}
        return {"action": "navigate", "url": best, "reason": "best-ranked link from an earlier page"}

    @staticmethod
    def _safe(link: Link) -> bool:
        try:
            check_link(link)
        except ActionError:
            return False
        return True

    @staticmethod
    def _rank(text: str, keywords: set[str]) -> float:
        lowered = text.lower()
        score = 3.0 * sum(1 for k in keywords if k in lowered)
        score += sum(1 for w in _SCOUTING_WORDS if re.search(rf"\b{w}", lowered))
        if lowered.startswith("@"):  # a profile handle
            score += 1
        return score


_POLICY_PROMPT = """You are a careful, READ-ONLY research assistant scouting artists for an art magazine.
Goal: {goal}
Criteria: medium={mediums}; area={areas}; themes={themes}; find at least {count} matching artists.
Artists already found: {found}
Recent steps: {history}

You may ONLY use these actions (JSON):
  {{"action": "click_link", "link_id": <id from LINKS>, "reason": "..."}}
  {{"action": "navigate", "url": "<http(s) url>", "reason": "..."}}
  {{"action": "scroll", "reason": "..."}}
  {{"action": "read", "reason": "..."}}
  {{"action": "done", "reason": "..."}}
Never like, follow, message, comment, log in or fill forms; such actions are rejected.
Pages already visited (do NOT open them again): {visited}
Prefer artist profiles, portfolios and exhibition pages you have not visited yet.
If every useful link is already visited, reply with "done".

CURRENT PAGE:
{page}

Reply with exactly one JSON action."""


class OllamaPolicy:
    """Local-LLM policy. Malformed replies become an ``invalid`` action the loop records.

    Small models loop between the same two pages if they cannot see where they
    have been, so the policy keeps the set of visited URLs and flags them in
    the prompt.
    """

    def __init__(self, client: OllamaClient, *, fallback: bool = True) -> None:
        self.client = client
        self.visited: set[str] = set()
        self.frontier = HeuristicPolicy() if fallback else None
        self.overrides = 0
        self._last_in_page: str | None = None

    def choose(self, query: ScoutQuery, observation: Observation, history: list[dict[str, Any]]) -> RawAction:
        """Ask the model for one action; an LLM failure becomes an ``invalid`` action."""
        self.visited.add(urldefrag(observation.url).url)
        recent = [f"{str(h['action'])[:80]} -> {h['status']} {h['detail']}".strip() for h in history[-6:]]
        prompt = _POLICY_PROMPT.format(
            goal=query.goal,
            mediums=sorted(query.mediums) or "any",
            areas=sorted(query.areas) or "any",
            themes=sorted(query.themes) or "any",
            count=query.min_matches,
            found=", ".join(history[-1]["matches"]) if history else "none",
            history="; ".join(recent) or "none",
            visited=", ".join(sorted(self.visited)),
            page=observation.to_prompt(visited=frozenset(self.visited)),
        )
        try:
            action = self.client.generate_json(prompt)
        except LLMError as error:
            return {"action": "invalid", "reason": str(error)}
        return self._guard_against_giving_up(query, observation, action)

    def _guard_against_giving_up(self, query: ScoutQuery, observation: Observation, action: RawAction) -> RawAction:
        """Small models often stall while good links remain: they say ``done``, reopen a
        visited page, or keep scrolling/reading the same page.

        In that case the heuristic frontier picks the next page instead; otherwise
        the model's choice stands and its target is removed from the frontier. One
        scroll or read per page is allowed; a second in a row on the same URL is a stall.
        """
        if self.frontier is None:
            return action
        self.frontier.update(query, observation)
        target = _target_url(action, observation)
        in_page = action.get("action") in {"scroll", "read"}
        stalls = in_page and self._last_in_page == observation.url
        self._last_in_page = observation.url if in_page else None
        gives_up = action.get("action") == "done" or stalls or (target is not None and self.frontier.is_visited(target))
        if gives_up and self.frontier.has_unvisited():
            self._last_in_page = None
            self.overrides += 1
            fallback = self.frontier.pop(observation)
            fallback["reason"] = f"fallback: model proposed {str(action)[:80]}"
            return fallback
        if target is not None:
            self.frontier.mark_visited(target)
        return action


def _target_url(action: RawAction, observation: Observation) -> str | None:
    """URL a raw (unvalidated) action would open, if any."""
    url = action.get("url")
    if action.get("action") == "navigate" and isinstance(url, str):
        return url
    if action.get("action") in {"click_link", "click"}:
        try:
            link = observation.link(int(action["link_id"]))
        except (KeyError, TypeError, ValueError):
            return None
        return link.href if link else None
    return None
