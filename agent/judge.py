"""Decide whether the scouting goal is satisfied."""

from __future__ import annotations

from dataclasses import dataclass

from .cards import ArtistCard
from .llm import LLMError, OllamaClient
from .query import ScoutQuery


@dataclass(frozen=True)
class Verdict:
    satisfied: bool
    reason: str


_JUDGE_PROMPT = """Goal: {goal}
Candidate artists (name | medium | area | themes):
{cards}
Do these candidates satisfy the goal? Reply JSON {{"satisfied": true|false, "reason": "..."}}."""


class Judge:
    """Explicit criteria first (enough cards meeting medium/area), then an optional LLM check.

    The explicit check is a hard gate: the LLM can veto a success but can never
    declare one on its own, which keeps runs honest when the model is optimistic.
    """

    def __init__(self, llm: OllamaClient | None = None) -> None:
        self.llm = llm

    def evaluate(self, query: ScoutQuery, matches: list[ArtistCard]) -> Verdict:
        if len(matches) < query.min_matches:
            return Verdict(False, f"{len(matches)}/{query.min_matches} matching artists")
        if self.llm is None:
            return Verdict(True, f"{len(matches)} matching artists meet the explicit criteria")
        listing = "\n".join(f"{c.name} | {', '.join(c.medium)} | {c.area} | {', '.join(c.themes)}" for c in matches)
        try:
            reply = self.llm.generate_json(_JUDGE_PROMPT.format(goal=query.goal, cards=listing))
        except LLMError as error:
            return Verdict(False, f"LLM judge unavailable: {error}")
        return Verdict(bool(reply.get("satisfied")), str(reply.get("reason", "LLM judge")))
