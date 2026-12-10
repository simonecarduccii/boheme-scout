"""Policies propose the next browser action. They never touch the browser."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Protocol
from urllib.parse import urldefrag

from .actions import ActionError, check_link
from .llm import LLMError, OllamaClient
from .observe import Observation
from .query import ScoutQuery

RawAction = dict[str, Any]

# Link words that usually lead to artist information.
_SCOUTING_WORDS = ("artist", "portfolio", "exhibition", "mostra", "show", "profile", "about", "work")


class Policy(Protocol):
    def choose(self, query: ScoutQuery, observation: Observation, history: list[dict[str, Any]]) -> RawAction: ...


class ScriptedPolicy:
    """Replays a fixed list of actions, then says ``done``. Used as the fake LLM in tests."""

    def __init__(self, actions: Iterable[RawAction]) -> None:
        self._actions = iter(actions)

    def choose(self, query: ScoutQuery, observation: Observation, history: list[dict[str, Any]]) -> RawAction:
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
        self._visited.add(urldefrag(observation.url).url)
        keywords = query.keywords
        for link in observation.links:
            url = urldefrag(link.href).url
            if url in self._visited or url in self._frontier or not self._safe(link):
                continue
            self._order += 1
            self._frontier[url] = (self._rank(link.text + " " + url, keywords), -self._order)
        if not self._frontier:
            return {"action": "done", "reason": "no unvisited links left"}
        best = max(self._frontier, key=self._frontier.__getitem__)
        del self._frontier[best]
        self._visited.add(best)
        on_page = next((lk for lk in observation.links if urldefrag(lk.href).url == best), None)
        if on_page is not None:
            return {"action": "click_link", "link_id": on_page.id, "reason": "best-ranked link"}
        return {"action": "navigate", "url": best, "reason": "best-ranked link from an earlier page"}

    @staticmethod
    def _safe(link: Any) -> bool:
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

    def __init__(self, client: OllamaClient) -> None:
        self.client = client
        self.visited: set[str] = set()

    def choose(self, query: ScoutQuery, observation: Observation, history: list[dict[str, Any]]) -> RawAction:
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
            return self.client.generate_json(prompt)
        except LLMError as error:
            return {"action": "invalid", "reason": str(error)}
