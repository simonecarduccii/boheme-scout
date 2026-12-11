"""Command line: ``python -m agent.opendata <command>``.

fetch          download Wikidata artists and a sample of their ULAN records into data/raw
fetch-distractors  download ULAN-only records (namesakes, related people) for the matching evaluation
eval-match     identity resolution on the held-out split vs the exact-name baseline
match          link Wikidata and ULAN records, write merged (enriched) profiles
graph          build the artist / gallery / exhibition / movement graph and export it
eval-affinity  affinity ranking vs popularity and random baselines
eval-theme     theme ranking (embeddings) vs keyword, popularity and random baselines
queue          write the review queue JSON (never sent anywhere)
opencall       daily: an open-call brief (file or text) -> ranked review queue, JSON + Markdown
all            match, graph and queue in one go (expects fetched data)
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .affinity import EditorialProfile
from .brief import read_brief
from .embeddings import EmbeddingError, OllamaEmbedder, brief_similarities
from .eval_affinity import evaluate_cross_source, evaluate_cross_source_briefs, evaluate_references
from .eval_match import evaluate
from .eval_theme import collect_theme_data, evaluate_themes
from .fetch import fetch_all, fetch_distractors
from .http import PoliteClient
from .matching import LogisticModel, Match, ScoredMatcher
from .merge import ArtistProfile, merge_records
from .network import build_network, export_network, summary
from .opencall import run_opencall
from .paths import DataPaths
from .records import load_jsonl
from .review import build_queue, write_queue
from .wikitext import collect_texts

DEFAULT_PROFILE = Path("profiles/example.json")


def _write_json(payload: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _require(paths: DataPaths) -> None:
    missing = [p for p in (paths.wikidata, paths.ulan) if not p.exists()]
    if missing:
        raise SystemExit(f"missing {', '.join(map(str, missing))}: run `python -m agent.opendata fetch` first")


def cmd_fetch(args: argparse.Namespace, paths: DataPaths) -> int:
    client = PoliteClient(cache_dir=paths.cache, min_interval=args.min_interval)
    fetch_all(paths, client, min_year=args.min_year, ulan_sample=args.ulan_sample, refresh_wikidata=args.refresh)
    return 0


def cmd_fetch_distractors(args: argparse.Namespace, paths: DataPaths) -> int:
    _require(paths)
    fetch_distractors(paths, PoliteClient(cache_dir=paths.cache, min_interval=args.min_interval), n=args.n)
    return 0


def cmd_eval_match(args: argparse.Namespace, paths: DataPaths) -> int:
    _require(paths)
    wikidata_records, pool = load_jsonl(paths.wikidata), load_jsonl(paths.ulan)
    distractors = load_jsonl(paths.distractors) if paths.distractors.exists() and not args.no_distractors else []
    report = evaluate(wikidata_records, pool, distractors=distractors, bootstrap=args.bootstrap, log=print)
    _write_json(report["model"], paths.model)
    _write_json(report, args.out)
    sizes = report["sizes"]
    print(f"test: {sizes['gold_test']} gold links, {sizes['distractors_test']} ULAN-only distractors")
    for name, result in report["systems"].items():
        t = result["test"]
        ci = result["test_ci95"]["f1"]
        print(
            f"{name:22s} P={t['precision']:.3f} R={t['recall']:.3f} F1={t['f1']:.3f} "
            f"(95% CI {ci[0]:.3f}-{ci[1]:.3f}) FP on distractors={t['fp_on_distractors']}"
        )
    print(f"blocking recall (test): {report['blocking_recall_test']:.3f}; report: {args.out}; model: {paths.model}")
    return 0


def _load_model(paths: DataPaths) -> LogisticModel:
    if not paths.model.exists():
        raise SystemExit(f"missing {paths.model}: run `python -m agent.opendata eval-match` first (it fits on dev)")
    return LogisticModel.from_dict(json.loads(paths.model.read_text(encoding="utf-8")))


def run_match(paths: DataPaths) -> list[ArtistProfile]:
    _require(paths)
    wikidata, ulan = load_jsonl(paths.wikidata), load_jsonl(paths.ulan)
    matches = ScoredMatcher(_load_model(paths)).match(wikidata, ulan)
    _write_json([m.__dict__ for m in matches], paths.matches)
    profiles = merge_records(wikidata, ulan, matches)
    paths.merged.parent.mkdir(parents=True, exist_ok=True)
    with paths.merged.open("w", encoding="utf-8") as handle:
        for profile in profiles:
            handle.write(json.dumps(profile.to_dict(), ensure_ascii=False) + "\n")
    print(f"matched {len(matches)} pairs; {len(profiles)} profiles in {paths.merged}")
    return profiles


def load_profiles(paths: DataPaths) -> list[ArtistProfile]:
    """Rebuild merged profiles from raw records and the saved matches (no re-scoring)."""
    _require(paths)
    if not paths.matches.exists():
        return run_match(paths)
    matches = [
        Match(m["left"], m["right"], m["score"], tuple(m["reasons"]))
        for m in json.loads(paths.matches.read_text(encoding="utf-8"))
    ]
    return merge_records(load_jsonl(paths.wikidata), load_jsonl(paths.ulan), matches)


def cmd_match(args: argparse.Namespace, paths: DataPaths) -> int:
    run_match(paths)
    return 0


def cmd_graph(args: argparse.Namespace, paths: DataPaths) -> int:
    graph = build_network(load_profiles(paths))
    files = export_network(graph, paths.out)
    stats = summary(graph)
    _write_json(stats, paths.out / "graph_summary.json")
    print(json.dumps(stats, indent=2))
    print(f"exported {files['graphml']} and {files['json']}")
    return 0


def cmd_eval_affinity(args: argparse.Namespace, paths: DataPaths) -> int:
    _require(paths)
    profile = EditorialProfile.load(args.profile)
    wikidata_records, pool = load_jsonl(paths.wikidata), load_jsonl(paths.ulan)
    report: dict[str, Any] = {
        "profile": profile.name,
        "cross_source": evaluate_cross_source(profile, wikidata_records, pool),
    }
    multi = evaluate_cross_source_briefs(wikidata_records, pool)
    references = evaluate_references(profile, load_profiles(paths)) if profile.reference_artists else None
    if references is not None:
        report["references"] = references
    report["cross_source_briefs"] = multi
    _write_json(report, args.out)
    for label, part in report.items():
        if label == "cross_source_briefs":
            continue
        if not isinstance(part, dict):
            continue
        print(f"[{label}] n={part['n']} positives={part['positives']}")
        for system in ("affinity", "baseline_popularity", "baseline_random_mean_of_20"):
            m = part[system]
            print(f"  {system:28s} AUC={m['auc']:.3f} AP={m['average_precision']:.3f} P@50={m['precision_at_50']:.3f}")
    print(f"[cross_source_briefs] {len(multi['briefs'])} briefs, {multi['total_positives']} positives in total; macro:")
    for system, m in multi["macro"].items():
        print(f"  {system:28s} AUC={m['auc']:.3f} AP={m['average_precision']:.3f} P@50={m['precision_at_50']:.3f}")
    print(f"report: {args.out}")
    return 0


def cmd_eval_theme(args: argparse.Namespace, paths: DataPaths) -> int:
    client = PoliteClient(cache_dir=paths.cache)
    texts, genres_of, popularity, descriptions = collect_theme_data(client)
    embedder = OllamaEmbedder(url=args.ollama_url, model=args.embed_model, cache_dir=paths.embeddings)
    report = evaluate_themes(texts, genres_of, popularity, descriptions, embedder)
    _write_json(report, args.out)
    print(f"population: {report['population']} artists; genres evaluated: {len(report['genres'])}")
    for name, m in sorted(report["macro"].items(), key=lambda kv: -kv[1]["auc"]):
        print(f"  {name:20s} macro AUC={m['auc']:.3f} AP={m['average_precision']:.3f} P@10={m['precision_at_10']:.3f}")
    print(f"report: {args.out}")
    return 0


def cmd_queue(args: argparse.Namespace, paths: DataPaths) -> int:
    profile = EditorialProfile.load(args.profile)
    queue = build_queue(load_profiles(paths), profile, limit=args.limit)
    out = write_queue(queue, args.out or paths.out / "review_queue.json")
    print(f"{len(queue['items'])} candidates written to {out} (nothing was sent to Notion or the admin)")
    return 0


def cmd_opencall(args: argparse.Namespace, paths: DataPaths) -> int:
    text = read_brief(args.brief)
    client = PoliteClient(cache_dir=paths.cache)
    texts_fn = None if args.no_text else (lambda arts: collect_texts(client, [(a.id, a.description) for a in arts]))
    similarity_fn, label = None, ""
    if not args.no_embeddings:
        embedder = OllamaEmbedder(url=args.ollama_url, model=args.embed_model, cache_dir=paths.embeddings)
        try:
            embedder.embed(["search_query: ping"])
        except EmbeddingError as error:
            print(f"warning: {error}; continuing with theme keywords only (start Ollama or pass --no-embeddings)")
        else:
            label = f"{args.embed_model} (Ollama, local), best sentence vs brief theme"

            def similarity_fn(query: str, bodies: Mapping[str, str]) -> dict[str, tuple[float, str]]:
                sims = brief_similarities(embedder, query, bodies)
                return {key: (s.score, s.snippet) for key, s in sims.items()}

    json_path, md_path, queue = run_opencall(
        text,
        load_profiles(paths),
        args.out_dir or paths.out / "opencall",
        limit=args.limit,
        shortlist_size=args.shortlist,
        texts=texts_fn,
        similarity=similarity_fn,
        similarity_label=label,
    )
    brief = queue["brief"]
    print(
        f"brief: disciplines={brief['disciplines'] or 'any'} area={brief['area'] or 'any'} "
        f"age={brief['career'] or 'any'} theme={brief['theme_keywords']}"
    )
    for rank, item in enumerate(queue["items"][:10], 1):
        print(f"{rank:2d}. {item['score']:.2f}  {item['name']}  — {'; '.join(item['reasons'][:3])}")
    flagged = sum(1 for i in queue["items"] if i["warnings"])
    print(f"{len(queue['items'])} candidates ({flagged} with dates to check) -> {json_path} and {md_path}")
    print("nothing was sent anywhere")
    return 0


def cmd_all(args: argparse.Namespace, paths: DataPaths) -> int:
    run_match(paths)
    cmd_graph(args, paths)
    return cmd_queue(args, paths)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m agent.opendata", description=__doc__.split("\n\n")[0])
    parser.add_argument("--data-dir", type=Path, default=Path("data"), help="where downloads and outputs live")
    sub = parser.add_subparsers(dest="command", required=True)

    fetch = sub.add_parser("fetch", help="download Wikidata artists and ULAN records")
    fetch.add_argument("--min-year", type=int, default=1960, help="earliest birth year (contemporary scope)")
    fetch.add_argument("--ulan-sample", type=int, default=2000, help="how many ULAN records to download")
    fetch.add_argument("--min-interval", type=float, default=1.0, help="seconds between requests to one host")
    fetch.add_argument("--refresh", action="store_true", help="re-download Wikidata even if present")
    fetch.set_defaults(func=cmd_fetch)

    fd = sub.add_parser("fetch-distractors", help="download ULAN-only records (namesakes, related people)")
    fd.add_argument("--n", type=int, default=600)
    fd.add_argument("--min-interval", type=float, default=1.0)
    fd.set_defaults(func=cmd_fetch_distractors)

    ev = sub.add_parser("eval-match", help="evaluate identity resolution on the held-out split")
    ev.add_argument("--out", type=Path, default=Path("eval/opendata/match_results.json"))
    ev.add_argument("--bootstrap", type=int, default=500)
    ev.add_argument("--no-distractors", action="store_true", help="ignore data/raw/ulan_distractors.jsonl")
    ev.set_defaults(func=cmd_eval_match)

    sub.add_parser("match", help="link records and write merged profiles").set_defaults(func=cmd_match)
    sub.add_parser("graph", help="build and export the relationship graph").set_defaults(func=cmd_graph)

    ea = sub.add_parser("eval-affinity", help="affinity vs popularity on held-out labels")
    ea.add_argument("--profile", type=Path, default=DEFAULT_PROFILE)
    ea.add_argument("--out", type=Path, default=Path("eval/opendata/affinity_results.json"))
    ea.set_defaults(func=cmd_eval_affinity)

    et = sub.add_parser("eval-theme", help="theme ranking vs keyword/popularity baselines (needs Ollama)")
    et.add_argument("--out", type=Path, default=Path("eval/opendata/theme_results.json"))
    et.add_argument("--ollama-url", default="http://localhost:11434")
    et.add_argument("--embed-model", default="nomic-embed-text")
    et.set_defaults(func=cmd_eval_theme)

    for name, func in (("queue", cmd_queue), ("all", cmd_all)):
        q = sub.add_parser(name, help="write the review queue JSON" if name == "queue" else "match + graph + queue")
        q.add_argument("--profile", type=Path, default=DEFAULT_PROFILE)
        q.add_argument("--limit", type=int, default=200)
        q.add_argument("--out", type=Path, default=None)
        q.set_defaults(func=func)
    oc = sub.add_parser("opencall", help="brief -> ranked review queue (JSON + Markdown)")
    oc.add_argument("--brief", required=True, help="path to a .md/.txt brief, or the brief text itself")
    oc.add_argument("--limit", type=int, default=50)
    oc.add_argument("--out-dir", type=Path, default=None, help="default: <data-dir>/out/opencall")
    oc.add_argument("--shortlist", type=int, default=150, help="candidates that get long text and embeddings")
    oc.add_argument("--no-text", action="store_true", help="skip Wikipedia leads (descriptions only)")
    oc.add_argument("--no-embeddings", action="store_true", help="theme by keywords only (no Ollama)")
    oc.add_argument("--ollama-url", default="http://localhost:11434")
    oc.add_argument("--embed-model", default="nomic-embed-text")
    oc.set_defaults(func=cmd_opencall)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.func(args, DataPaths(args.data_dir))
    return result


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
