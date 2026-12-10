"""``python -m bench``: run the benchmark, write ``bench/results.json`` and ``docs/benchmark.png``.

The offline heuristic row is deterministic. The ``qwen3:8b`` row (thinking off,
temperature 0, fixed seed) runs only when a local Ollama server answers and has
the model; otherwise it is skipped and the reason is recorded in the results.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.config import ScoutConfig
from agent.llm import ollama_available

from .runner import Mode, load_tasks, run_mode

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "bench" / "results.json"
BEFORE = ROOT / "bench" / "results_before.json"
CHART = ROOT / "docs" / "benchmark.png"


def build_parser() -> argparse.ArgumentParser:
    """Command line options for the benchmark."""
    parser = argparse.ArgumentParser(prog="python -m bench", description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--model", default="qwen3:8b", help="Ollama model for the LLM row (default: %(default)s)")
    parser.add_argument("--ollama-url", default=ScoutConfig.ollama_url)
    parser.add_argument("--offline-only", action="store_true", help="skip the LLM row even if Ollama is up")
    parser.add_argument("--max-steps", type=int, default=15)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--out", type=Path, default=RESULTS, help="results JSON (default: bench/results.json)")
    parser.add_argument("--chart", type=Path, default=CHART, help="PNG chart (default: docs/benchmark.png)")
    parser.add_argument("--keep-runs", type=Path, default=None, help="also save every run folder under this path")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run all modes and write the results and the chart."""
    args = build_parser().parse_args(argv)
    tasks = load_tasks()
    modes: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []

    print("boheme-scout: offline heuristic baseline")
    offline = run_mode(
        Mode("offline heuristic"), tasks, max_steps=args.max_steps, seed=args.seed, out_dir=args.keep_runs
    )
    modes.append({"key": "offline", **offline.to_dict()})

    label = f"{args.model} (think off, hybrid extractor)"
    ok, reason = (
        (False, "disabled with --offline-only") if args.offline_only else ollama_available(args.ollama_url, args.model)
    )
    if ok:
        print(f"boheme-scout: {label}")
        llm = run_mode(
            Mode(label, offline=False, model=args.model),
            tasks,
            max_steps=args.max_steps,
            seed=args.seed,
            out_dir=args.keep_runs,
        )
        modes.append({"key": "llm", **llm.to_dict()})
    else:
        print(f"skipping the {args.model} row: {reason}", file=sys.stderr)
        skipped.append({"mode": label, "reason": reason})

    results = {
        "project": "boheme-scout",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "environment": {"python": platform.python_version(), "platform": platform.platform(terse=True)},
        "settings": {
            "max_steps": args.max_steps,
            "seed": args.seed,
            "delay_s": 0,
            "tasks": len(tasks),
            "llm_temperature": 0,
            "llm_think": False,
        },
        "modes": modes,
        "skipped": skipped,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")

    from .chart import render

    before = json.loads(BEFORE.read_text(encoding="utf-8")) if BEFORE.exists() else None
    render(results, before, args.chart)
    print(f"wrote {args.chart}")
    for mode in modes:
        s = mode["summary"]
        print(
            f"  {s['mode']:<44} P={s['precision']:.2f} R={s['recall']:.2f} "
            f"goals={s['goals_reached']}/{s['tasks']} t={s['mean_seconds_per_task']:.2f}s"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
