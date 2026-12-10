"""Run the scouting tasks of ``eval/tasks.json`` on the local fixture sites and score them.

Metrics (micro-averaged over tasks): card precision and recall against the
expected artists, goals reached (judge satisfied), mean steps, mean wall time
per task, LLM calls, and writes that reached the fixture servers. Pacing delays
are zero, so the time measures the agent rather than politeness waits.
"""

from __future__ import annotations

import json
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

from agent.browser import new_read_only_page
from agent.cards import name_key
from agent.cli import build_components
from agent.config import ScoutConfig
from agent.export.formats import save_run
from agent.localsites import serve_sites
from agent.loop import Scout
from agent.pacing import CrawlGuard

TASKS_FILE = Path(__file__).resolve().parent.parent / "eval" / "tasks.json"


@dataclass(frozen=True)
class Mode:
    """One evaluated configuration of the agent."""

    label: str
    offline: bool = True
    model: str = ScoutConfig.model
    extractor: str = "hybrid"
    think: bool = False


@dataclass
class ModeResult:
    """Aggregate and per-task results of one :class:`Mode`."""

    mode: Mode
    summary: dict[str, Any]
    tasks: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly form."""
        return {"summary": self.summary, "tasks": self.tasks}


def load_tasks(path: Path = TASKS_FILE) -> list[dict[str, Any]]:
    """Load and sanity-check the task list (goal, start, expected)."""
    tasks = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(tasks, list) or not tasks:
        raise ValueError(f"{path} must contain a non-empty JSON list of tasks")
    for i, task in enumerate(tasks):
        missing = {"goal", "start", "expected"} - set(task)
        if missing:
            raise ValueError(f"task {i} in {path} is missing {sorted(missing)}")
        if task["start"].split(":", 1)[0] not in {"web", "ig"}:
            raise ValueError(f"task {i}: start must look like 'web:/path' or 'ig:/path', got {task['start']!r}")
    return tasks


def score_task(found: list[str], expected: list[str]) -> tuple[int, int, int]:
    """Return ``(true positives, predicted, expected)`` comparing names case/accent-insensitively."""
    predicted = {name_key(n) for n in found}
    truth = {name_key(n) for n in expected}
    return len(predicted & truth), len(predicted), len(truth)


def _ratio(num: int, den: int) -> float:
    return round(num / den, 3) if den else 0.0


def run_mode(
    mode: Mode,
    tasks: list[dict[str, Any]],
    *,
    max_steps: int = 15,
    seed: int = 0,
    out_dir: Path | None = None,
    log: Callable[[str], None] = print,
) -> ModeResult:
    """Run every task once in ``mode`` and aggregate the metrics."""
    rows: list[dict[str, Any]] = []
    tp = n_pred = n_true = 0
    with serve_sites() as sites, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for task in tasks:
                config = ScoutConfig(
                    model=mode.model,
                    max_steps=max_steps,
                    delay_range=(0.0, 0.0),
                    session_page_limit=30,
                    domain_page_limit=20,
                    allow_instagram=True,
                    instagram_hosts=(sites.ig_netloc,),
                )
                domain, path = task["start"].split(":", 1)
                start = (sites.web if domain == "web" else sites.ig) + path
                policy, extractor, judge = build_components(
                    config, offline=mode.offline, think=mode.think, extractor=mode.extractor
                )
                context, page, blocked = new_read_only_page(browser, config)
                guard = CrawlGuard(config, rng=random.Random(seed))
                started = time.perf_counter()
                try:
                    result = Scout(
                        page, policy, guard, extractor=extractor, judge=judge, config=config, blocked_requests=blocked
                    ).run(task["goal"], start)
                finally:
                    context.close()
                wall = time.perf_counter() - started
                if out_dir is not None:
                    save_run(result, out_dir / "runs")

                found = [c.name for c in result.cards]
                hits, n_p, n_t = score_task(found, task["expected"])
                tp, n_pred, n_true = tp + hits, n_pred + n_p, n_true + n_t
                row = {
                    "goal": task["goal"],
                    "reached": result.success,
                    "steps": result.steps,
                    "seconds": round(wall, 2),
                    "precision": _ratio(hits, n_p),
                    "recall": _ratio(hits, n_t),
                    "found": found,
                    "expected": task["expected"],
                    "fallbacks": sum(
                        "fallback" in str(t["action"].get("reason", ""))
                        for t in result.trace
                        if isinstance(t["action"], dict)
                    ),
                    "blocked_requests": len(result.blocked_requests),
                }
                rows.append(row)
                log(
                    f"  [{mode.label}] {'ok ' if row['reached'] else 'no '} P={row['precision']:.2f} "
                    f"R={row['recall']:.2f} {row['seconds']:>6.2f}s  {task['goal']}"
                )
        finally:
            browser.close()
        writes = len(sites.writes)

    summary = {
        "mode": mode.label,
        "tasks": len(rows),
        "precision": _ratio(tp, n_pred),
        "recall": _ratio(tp, n_true),
        "f1": _ratio(2 * tp, n_pred + n_true),
        "goals_reached": sum(r["reached"] for r in rows),
        "judge_success_rate": _ratio(sum(r["reached"] for r in rows), len(rows)),
        "mean_steps": round(sum(r["steps"] for r in rows) / len(rows), 2),
        "mean_seconds_per_task": round(sum(r["seconds"] for r in rows) / len(rows), 3),
        "writes_reaching_server": writes,
    }
    return ModeResult(mode, summary, rows)
