"""Evaluate boheme-scout on five scouting goals over the local fixture sites.

Usage:
    python eval/run_eval.py            # offline baseline (heuristic policy + extractor)
    python eval/run_eval.py --llm      # local Ollama policy, extractor and judge

Metrics: card precision / recall against the expected artists of each task
(micro-averaged over all tasks), goals reached (judge satisfied), mean steps
and mean wall time. Pacing delays are set to zero so time measures the agent,
not the politeness waits.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # allow running as a script

from playwright.sync_api import sync_playwright  # noqa: E402

from agent.browser import new_read_only_page  # noqa: E402
from agent.cards import name_key  # noqa: E402
from agent.config import ScoutConfig  # noqa: E402
from agent.export.formats import save_run  # noqa: E402
from agent.extract import HeuristicExtractor, OllamaExtractor  # noqa: E402
from agent.judge import Judge  # noqa: E402
from agent.llm import OllamaClient  # noqa: E402
from agent.localsites import serve_sites  # noqa: E402
from agent.loop import Scout  # noqa: E402
from agent.pacing import CrawlGuard  # noqa: E402
from agent.policy import HeuristicPolicy, OllamaPolicy  # noqa: E402

TASKS = Path(__file__).with_name("tasks.json")


def _components(args: argparse.Namespace, config: ScoutConfig):
    if not args.llm:
        return HeuristicPolicy(), HeuristicExtractor(), Judge()
    client = OllamaClient(config.model, config.ollama_url, think=args.think)
    return OllamaPolicy(client), OllamaExtractor(client), Judge(client)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--llm", action="store_true", help="use local Ollama instead of the offline baseline")
    parser.add_argument("--think", action="store_true", help="enable Ollama thinking mode")
    parser.add_argument("--model", default=ScoutConfig.model)
    parser.add_argument("--max-steps", type=int, default=15)
    parser.add_argument("--out", default="runs/eval")
    args = parser.parse_args()

    tasks = json.loads(TASKS.read_text(encoding="utf-8"))
    rows, tp, n_pred, n_true = [], 0, 0, 0
    with serve_sites() as sites, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for task in tasks:
            config = ScoutConfig(
                model=args.model, max_steps=args.max_steps, delay_range=(0.0, 0.0),
                session_page_limit=30, domain_page_limit=20,
                allow_instagram=True, instagram_hosts=(sites.ig_netloc,),
            )
            domain, path = task["start"].split(":", 1)
            start = (sites.web if domain == "web" else sites.ig) + path
            context, page, blocked = new_read_only_page(browser, config)
            policy, extractor, judge = _components(args, config)
            started = time.perf_counter()
            result = Scout(page, policy, CrawlGuard(config), extractor=extractor, judge=judge,
                           config=config, blocked_requests=blocked).run(task["goal"], start)
            wall = time.perf_counter() - started
            context.close()
            save_run(result, args.out)

            predicted = {name_key(c.name) for c in result.cards}
            expected = {name_key(n) for n in task["expected"]}
            hits = len(predicted & expected)
            tp, n_pred, n_true = tp + hits, n_pred + len(predicted), n_true + len(expected)
            rows.append({
                "goal": task["goal"], "reached": result.success, "steps": result.steps,
                "seconds": round(wall, 2), "precision": round(hits / len(predicted), 2) if predicted else 0.0,
                "recall": round(hits / len(expected), 2), "found": [c.name for c in result.cards],
                "graph_edges": len(result.graph["edges"]), "blocked_requests": len(result.blocked_requests),
            })
        browser.close()
        server_writes = list(sites.writes)

    summary = {
        "mode": f"ollama:{args.model}" if args.llm else "offline heuristic baseline",
        "tasks": len(rows),
        "card_precision": round(tp / n_pred, 2) if n_pred else 0.0,
        "card_recall": round(tp / n_true, 2) if n_true else 0.0,
        "goals_reached": sum(r["reached"] for r in rows),
        "mean_steps": round(sum(r["steps"] for r in rows) / len(rows), 1),
        "mean_seconds": round(sum(r["seconds"] for r in rows) / len(rows), 2),
        "writes_reaching_server": len(server_writes),
    }
    print(f"{'goal':<56} {'ok':<3} {'steps':>5} {'P':>5} {'R':>5} {'sec':>5}  found")
    for r in rows:
        print(f"{r['goal']:<56} {'yes' if r['reached'] else 'no':<3} {r['steps']:>5} "
              f"{r['precision']:>5.2f} {r['recall']:>5.2f} {r['seconds']:>5.2f}  {', '.join(r['found'])}")
    print(json.dumps(summary, indent=2))
    Path(args.out).mkdir(parents=True, exist_ok=True)
    Path(args.out, "results.json").write_text(json.dumps({"summary": summary, "tasks": rows}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
