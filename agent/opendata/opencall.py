"""Daily command: open-call brief in, ranked review queue out (JSON in English + Markdown in Italian).

``python -m agent.opendata opencall --brief briefs/example_open_call.md``

Two stages, so the slow part only runs on plausible candidates:

1. every artist is scored on discipline, place and age (no theme yet); the best
   ``shortlist`` move on (default 150);
2. for those, long text is collected (Wikipedia lead when the artist has an
   article, else the descriptions), the theme is scored on it (keywords, and
   ``nomic-embed-text`` similarity through a local Ollama when available), and
   birth dates are checked against the text and the other source.

Nothing is sent anywhere: the two files are for editors, Notion import or the admin.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .affinity import EditorialProfile, ThemeEvidence, score_affinity
from .brief import BriefSummary, parse_brief
from .datecheck import check_dates
from .merge import ArtistProfile
from .review import build_queue, write_queue
from .wikitext import ArtistText

TextsFn = Callable[[Sequence[ArtistProfile]], Mapping[str, ArtistText]]
SimilarityFn = Callable[[str, Mapping[str, str]], Mapping[str, tuple[float, str]]]


def slugify(text: str, limit: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:limit].rstrip("-") or "open-call"


def _fmt_years(summary: BriefSummary) -> str:
    if summary.born_from and summary.born_to:
        return f"nate/i tra il {summary.born_from} e il {summary.born_to}"
    if summary.born_from:
        return f"nate/i dal {summary.born_from} in poi"
    if summary.born_to:
        return f"nate/i entro il {summary.born_to}"
    return "nessun limite"


CAREER_IT = {
    "mid-career": "metà carriera",
    "emerging (assumed: under 40)": "emergenti (inteso: sotto i 40 anni)",
}


def _career_it(career: str) -> str:
    if not career:
        return "non specificata"
    match = re.match(r"up to (\d+) years old", career)
    if match:
        return f"fino a {match.group(1)} anni"
    match = re.match(r"born from (\d{4})", career)
    if match:
        return f"nate/i dal {match.group(1)}"
    return CAREER_IT.get(career, career)


def render_markdown(queue: dict[str, Any], summary: BriefSummary) -> str:
    """Readable report for Bohème's editors, in Italian."""
    from .brief import DISCIPLINES_IT

    area = [{"Italy": "Italia", "Europe": "Europa"}.get(a, a) for a in summary.area]
    area = ["internazionale (nessun vincolo di luogo)" if a.startswith("international") else a for a in area]
    lines = [
        f"# Coda di revisione: {summary.title or 'open call'}",
        "",
        f"Generata il {queue['generated_at']} · {len(queue['items'])} candidature · stato di ogni voce: `pending`.",
        "Il punteggio misura l'aderenza al bando, non il valore artistico. Verificare sempre le fonti prima di "
        "contattare qualcuno.",
        "",
        "## Come è stato letto il bando",
        "",
        f"- **Tema:** {summary.theme or '(nessuno)'}",
        f"- **Parole chiave del tema:** {', '.join(summary.theme_keywords) or '(nessuna)'}",
        f"- **Discipline:** {', '.join(DISCIPLINES_IT.get(d, d) for d in summary.disciplines) or '(qualsiasi)'}",
        f"- **Area:** {', '.join(area) or '(qualsiasi)'}",
        f"- **Età / carriera:** {_career_it(summary.career)} ({_fmt_years(summary)})",
    ]
    if queue.get("semantic"):
        lines.append(f"- **Affinità di testo:** {queue['semantic']}")
    flagged = sum(1 for i in queue["items"] if i.get("warnings_it"))
    lines += ["", "## Candidature", ""]
    if flagged:
        age_limit = summary.born_from or summary.born_to
        where = "in fondo alla coda, perché il bando ha un limite d'età" if age_limit else "sotto"
        lines += [f"⚠ {flagged} candidature hanno date da verificare ({where}).", ""]
    if not queue["items"]:
        lines.append(
            "Nessuna candidatura raggiunge il punteggio minimo: allargare il bando (area, età) o scaricare più dati."
        )
    for rank, item in enumerate(queue["items"], 1):
        details = item.get("details", {})
        born = f", nata/o nel {details['birth_year']}" if details.get("birth_year") else ""
        flag = " ⚠ date da verificare" if item.get("warnings_it") else ""
        score = f"{item['score']:.2f}".replace(".", ",")
        lines.append(f"### {rank}. {item['name']} — {score}{born}{flag}")
        lines.append("")
        lines.extend(f"- {reason}" for reason in item.get("reasons_it") or item["reasons"])
        lines.extend(f"- ⚠ **Da verificare:** {warning}" for warning in item.get("warnings_it", []))
        sources = " · ".join(f"[{s['source']} {s['id']}]({s['url']})" for s in item["sources"])
        if details.get("text_url"):
            sources += f" · [{details['text_source']}]({details['text_url']})"
        lines.append(f"- Fonti: {sources}")
        if details.get("website"):
            lines.append(f"- Sito: {details['website']}")
        if details.get("conflicts") and not item.get("warnings_it"):
            lines.append(f"- ⚠ Le fonti non concordano: {'; '.join(details['conflicts'])}")
        lines.append("")
    lines.append(
        "Dati: Wikidata (CC0), Getty Union List of Artist Names® (ODC-By 1.0), estratti da Wikipedia (CC BY-SA 4.0)."
    )
    return "\n".join(lines).rstrip() + "\n"


def eligible(profile: EditorialProfile, components: Mapping[str, float], birth_year: int | None = None) -> bool:
    """Open calls state requirements: discipline, place and age set in the brief are hard filters.

    A known birth year must fall inside the call's range (no soft margin: a call for people born
    after April 1991 excludes 1990); the year of the cutoff itself stays in, the day is not known.
    """
    if profile.media and components["media"] <= 0:
        return False
    if profile.places and components["place"] <= 0:
        return False
    if birth_year is not None:
        if profile.born_from is not None and birth_year < profile.born_from:
            return False
        if profile.born_to is not None and birth_year > profile.born_to:
            return False
    return not ((profile.born_from or profile.born_to) and components["generation"] <= 0)


def shortlist(profile: EditorialProfile, artists: Sequence[ArtistProfile], n: int) -> list[ArtistProfile]:
    """Stage 1: eligible artists, best ``n`` by discipline, place and age (the theme needs the long text)."""
    structural = replace(profile, weights={k: v for k, v in profile.weights.items() if k != "theme"})
    scored = []
    for artist in artists:
        result = score_affinity(structural, artist)
        if result.score > 0 and eligible(profile, result.components, artist.birth_year):
            scored.append((result.score, artist.popularity, artist.id, artist))
    scored.sort(key=lambda s: (-s[0], -s[1], s[2]))
    return [s[3] for s in scored[:n]]


def run_opencall(
    brief_text: str,
    artists: Sequence[ArtistProfile],
    out_dir: Path,
    *,
    limit: int = 50,
    shortlist_size: int = 150,
    today: date | None = None,
    texts: TextsFn | None = None,
    similarity: SimilarityFn | None = None,
    similarity_label: str = "",
    generated_at: datetime | None = None,
) -> tuple[Path, Path, dict[str, Any]]:
    today = today or date.today()
    profile, summary = parse_brief(brief_text, today=today)
    candidates = shortlist(profile, artists, shortlist_size)
    long_texts: Mapping[str, ArtistText] = texts(candidates) if texts is not None else {}
    bodies = {
        a.id: (long_texts[a.id].text if a.id in long_texts else "") or a.description or "; ".join(a.occupations)
        for a in candidates
    }
    sims = similarity(summary.query, bodies) if similarity is not None and summary.query else {}
    themes = {
        a.id: ThemeEvidence(
            similarity=sims[a.id][0] if a.id in sims else None,
            snippet=sims[a.id][1] if a.id in sims else "",
            text=bodies[a.id],
            source=long_texts[a.id].source if a.id in long_texts else "",
        )
        for a in candidates
    }
    warnings = {a.id: check_dates(a, long_texts.get(a.id), current_year=today.year) for a in candidates}
    queue = build_queue(
        candidates,
        profile,
        limit=limit,
        generated_at=generated_at or datetime.now(timezone.utc),
        themes=themes,
        warnings=warnings,
    )
    if profile.born_from or profile.born_to:
        # eligibility hangs on the birth year: doubtful dates go after the clean ones, still visible
        queue["items"].sort(key=lambda item: bool(item.get("warnings")))
    for item in queue["items"]:
        text = long_texts.get(item["id"])
        if text is not None and text.url:
            item["details"]["text_source"] = text.source
            item["details"]["text_url"] = text.url
    queue["brief"] = summary.to_dict()
    if similarity_label:
        queue["semantic"] = similarity_label
    target = out_dir / f"{today.isoformat()}-{slugify(summary.title)}"
    json_path = write_queue(queue, target / "review_queue.json")
    md_path = target / "review_queue.md"
    md_path.write_text(render_markdown(queue, summary), encoding="utf-8")
    return json_path, md_path, queue
