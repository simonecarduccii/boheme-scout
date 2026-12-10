"""The observe -> extract -> judge -> act loop."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from playwright.sync_api import Error as PlaywrightError

from .actions import ActionError, execute, parse_action, resolve_target
from .cards import ArtistCard, CardBook
from .config import ScoutConfig
from .extract import Extractor, HeuristicExtractor
from .graph import build_graph
from .judge import Judge, Verdict
from .observe import observe
from .pacing import CrawlGuard
from .policy import Policy
from .query import ScoutQuery


@dataclass
class ScoutResult:
    """Outcome of one scouting session."""

    goal: str
    start_url: str
    success: bool
    stop_reason: str
    steps: int
    elapsed_s: float
    cards: list[ArtistCard]
    seen: list[ArtistCard]
    trace: list[dict[str, Any]] = field(default_factory=list)
    blocked_requests: list[str] = field(default_factory=list)

    @property
    def graph(self) -> dict[str, Any]:
        """Relationship graph among every artist seen during the session."""
        return build_graph(self.seen)

    def summary(self) -> dict[str, Any]:
        """JSON-friendly overview (no trace, no full cards)."""
        return {
            "goal": self.goal,
            "start_url": self.start_url,
            "success": self.success,
            "stop_reason": self.stop_reason,
            "steps": self.steps,
            "elapsed_s": round(self.elapsed_s, 2),
            "matches": [c.name for c in self.cards],
            "artists_seen": len(self.seen),
            "blocked_requests": self.blocked_requests,
        }


class Scout:
    """Drives one read-only scouting session on a Playwright page."""

    def __init__(
        self,
        page: Any,
        policy: Policy,
        guard: CrawlGuard,
        *,
        extractor: Extractor | None = None,
        judge: Judge | None = None,
        config: ScoutConfig | None = None,
        blocked_requests: list[str] | None = None,
    ) -> None:
        self.page = page
        self.policy = policy
        self.guard = guard
        self.extractor = extractor or HeuristicExtractor()
        self.judge = judge or Judge()
        self.config = config or guard.config
        self.blocked_requests = blocked_requests if blocked_requests is not None else []

    def run(self, goal: str, start_url: str) -> ScoutResult:
        """Scout from ``start_url`` until the goal is met, the policy stops or the step limit hits."""
        query = ScoutQuery.parse(goal)
        book = CardBook()
        trace: list[dict[str, Any]] = []
        started = time.monotonic()

        def finish(reason: str, verdict: Verdict | None = None) -> ScoutResult:
            matches = book.ranked(query)
            return ScoutResult(
                goal=goal,
                start_url=start_url,
                success=bool(verdict and verdict.satisfied),
                stop_reason=reason,
                steps=len(trace),
                elapsed_s=time.monotonic() - started,
                cards=matches,
                seen=book.all(),
                trace=trace,
                blocked_requests=list(self.blocked_requests),
            )

        decision = self.guard.admit(start_url)
        if not decision.allowed:
            return finish(f"start URL refused: {decision.reason}")
        try:
            self.page.goto(start_url, wait_until="domcontentloaded")
        except PlaywrightError as error:
            return finish(f"start URL failed to load: {str(error).splitlines()[0]}")

        while True:
            observation = observe(self.page, self.config.max_text_chars)
            book.add(self.extractor.extract(observation))
            matches = book.ranked(query)
            verdict = self.judge.evaluate(query, matches)
            if verdict.satisfied:
                return finish(f"goal satisfied: {verdict.reason}", verdict)
            if len(trace) >= self.config.max_steps:
                return finish(f"step limit ({self.config.max_steps}) reached: {verdict.reason}", verdict)

            raw = self.policy.choose(query, observation, trace)
            record: dict[str, Any] = {
                "step": len(trace) + 1,
                "url": observation.url,
                "action": raw,
                "status": "ok",
                "detail": "",
                "target": None,
                "matches": [c.name for c in matches],
                "t": round(time.monotonic() - started, 3),
            }
            trace.append(record)
            try:
                action = parse_action(raw)
                target = resolve_target(action, observation)
                record["target"] = target
                if action.kind == "done":
                    return finish(f"policy stopped: {action.reason or 'done'} ({verdict.reason})", verdict)
                if target is not None:
                    decision = self.guard.admit(target)
                    if not decision.allowed:
                        record.update(status="denied", detail=decision.reason)
                        continue
                execute(self.page, action, target)
            except ActionError as error:
                record.update(status=error.status, detail=str(error))
            except PlaywrightError as error:
                record.update(status="error", detail=str(error).splitlines()[0])
