"""Command line interface: ``python -m agent "goal" --url https://...``."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence

from .browser import read_only_session
from .config import ScoutConfig
from .export.formats import save_run
from .extract import HeuristicExtractor, OllamaExtractor
from .judge import Judge
from .llm import OllamaClient
from .loop import Scout
from .pacing import CrawlGuard
from .policy import HeuristicPolicy, OllamaPolicy


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="boheme-scout",
        description="Read-only artist scouting on public pages, driven by a local LLM.",
    )
    parser.add_argument("goal", help='e.g. "three emerging photographers in Turin for the open call"')
    parser.add_argument("--url", required=True, help="public page to start from")
    parser.add_argument("--model", default=ScoutConfig.model, help="Ollama model (default: %(default)s)")
    parser.add_argument("--ollama-url", default=ScoutConfig.ollama_url)
    parser.add_argument("--think", action="store_true", help="enable Ollama thinking mode")
    parser.add_argument("--offline", action="store_true", help="heuristic policy/extractor, no LLM")
    parser.add_argument("--max-steps", type=int, default=ScoutConfig.max_steps)
    parser.add_argument("--session-limit", type=int, default=ScoutConfig.session_page_limit)
    parser.add_argument("--domain-limit", type=int, default=ScoutConfig.domain_page_limit)
    parser.add_argument("--delay", type=float, nargs=2, metavar=("MIN", "MAX"), default=ScoutConfig.delay_range)
    parser.add_argument("--allow-instagram", action="store_true",
                        help="permit logged-out viewing of public Instagram pages (read the README first)")
    parser.add_argument("--instagram-host", action="append", default=[], metavar="HOST",
                        help="treat HOST as Instagram (used with the local fixture sites)")
    parser.add_argument("--out", default="runs", help="output folder (default: %(default)s)")
    parser.add_argument("--headed", action="store_true", help="show the browser window")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = ScoutConfig(
        model=args.model,
        ollama_url=args.ollama_url,
        max_steps=args.max_steps,
        session_page_limit=args.session_limit,
        domain_page_limit=args.domain_limit,
        delay_range=tuple(args.delay),
        allow_instagram=args.allow_instagram,
        instagram_hosts=ScoutConfig.instagram_hosts + tuple(args.instagram_host),
    )
    if args.offline:
        policy, extractor, judge = HeuristicPolicy(), HeuristicExtractor(), Judge()
    else:
        client = OllamaClient(config.model, config.ollama_url, think=args.think)
        policy, extractor, judge = OllamaPolicy(client), OllamaExtractor(client), Judge(client)

    with read_only_session(config, headless=not args.headed) as (page, blocked):
        scout = Scout(page, policy, CrawlGuard(config), extractor=extractor, judge=judge,
                      config=config, blocked_requests=blocked)
        result = scout.run(args.goal, args.url)

    folder = save_run(result, args.out)
    print(json.dumps(result.summary(), indent=2, ensure_ascii=False))
    for rank, card in enumerate(result.cards, 1):
        print(f"{rank:>2}. {card.name} ({card.score:.2f}) - {card.match_reason}")
    print(f"Saved trace and exports to {folder}")
    return 0 if result.success else 1


if __name__ == "__main__":
    raise SystemExit(main())
