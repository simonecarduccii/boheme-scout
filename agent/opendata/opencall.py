"""Daily command: open-call brief in, ranked review queue out (JSON + readable Markdown).

``python -m agent.opendata opencall --brief briefs/example_open_call.md``

Nothing is sent anywhere: the two files are for editors, Notion import or the admin.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .brief import BriefSummary, parse_brief
from .merge import ArtistProfile
from .review import build_queue, write_queue

SimilarityFn = Callable[[Sequence[ArtistProfile]], dict[str, float]]


def slugify(text: str, limit: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:limit].rstrip("-") or "open-call"


def _fmt_years(summary: BriefSummary) -> str:
    if summary.born_from and summary.born_to:
        return f"born {summary.born_from}-{summary.born_to}"
    if summary.born_from:
        return f"born {summary.born_from} or later"
    if summary.born_to:
        return f"born {summary.born_to} or earlier"
    return "any"


def render_markdown(queue: dict[str, Any], summary: BriefSummary) -> str:
    lines = [
        f"# Review queue: {summary.title or 'open call'}",
        "",
        f"Generated {queue['generated_at']} · {len(queue['items'])} candidates · status of every item: `pending`.",
        "Scores measure fit with the brief, not artistic merit. Check every source before contacting anyone.",
        "",
        "## How the brief was read",
        "",
        f"- **Theme:** {summary.theme or '(none)'}",
        f"- **Theme keywords:** {', '.join(summary.theme_keywords) or '(none)'}",
        f"- **Disciplines:** {', '.join(summary.disciplines) or '(any)'}",
        f"- **Area:** {', '.join(summary.area) or '(any)'}",
        f"- **Age / career:** {summary.career or 'not specified'} ({_fmt_years(summary)})",
    ]
    if queue.get("semantic"):
        lines.append(f"- **Semantic similarity:** {queue['semantic']}")
    lines += ["", "## Candidates", ""]
    if not queue["items"]:
        lines.append("No candidate reached the minimum score. Loosen the brief (area, age) or fetch more data.")
    for rank, item in enumerate(queue["items"], 1):
        details = item.get("details", {})
        born = f", born {details['birth_year']}" if details.get("birth_year") else ""
        lines.append(f"### {rank}. {item['name']} — {item['score']:.2f}{born}")
        lines.append("")
        lines.extend(f"- {reason}" for reason in item["reasons"])
        sources = " · ".join(f"[{s['source']} {s['id']}]({s['url']})" for s in item["sources"])
        lines.append(f"- Sources: {sources}")
        if details.get("website"):
            lines.append(f"- Website: {details['website']}")
        if details.get("conflicts"):
            lines.append(f"- ⚠ Sources disagree: {'; '.join(details['conflicts'])}")
        lines.append("")
    lines.append("Data: Wikidata (CC0) and Getty Union List of Artist Names® (ODC-By 1.0).")
    return "\n".join(lines).rstrip() + "\n"


def run_opencall(
    brief_text: str,
    artists: Sequence[ArtistProfile],
    out_dir: Path,
    *,
    limit: int = 50,
    today: date | None = None,
    similarity: SimilarityFn | None = None,
    similarity_label: str = "",
    generated_at: datetime | None = None,
) -> tuple[Path, Path, dict[str, Any]]:
    profile, summary = parse_brief(brief_text, today=today)
    sims = similarity(artists) if similarity is not None else None
    queue = build_queue(
        artists, profile, limit=limit, generated_at=generated_at or datetime.now(timezone.utc), similarities=sims
    )
    queue["brief"] = summary.to_dict()
    if similarity_label:
        queue["semantic"] = similarity_label
    stamp = (today or date.today()).isoformat()
    target = out_dir / f"{stamp}-{slugify(summary.title)}"
    json_path = write_queue(queue, target / "review_queue.json")
    md_path = target / "review_queue.md"
    md_path.write_text(render_markdown(queue, summary), encoding="utf-8")
    return json_path, md_path, queue
