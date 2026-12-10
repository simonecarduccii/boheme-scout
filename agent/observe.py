"""Turn a live page into a compact, model-friendly observation."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

# Runs inside the page. Collects only what a human visitor can read:
# metadata, structured data, headings, visible text and links.
_SNAPSHOT_JS = """
() => {
  const meta = {};
  for (const m of document.querySelectorAll('meta[property], meta[name]')) {
    const key = m.getAttribute('property') || m.getAttribute('name');
    meta[key] = m.getAttribute('content') || '';
  }
  const jsonLd = [...document.querySelectorAll('script[type="application/ld+json"]')]
    .map(s => s.textContent);
  const headings = [...document.querySelectorAll('h1, h2, h3')]
    .map(h => h.innerText.trim()).filter(Boolean);
  const links = [...document.querySelectorAll('a[href]')]
    .map(a => ({text: (a.innerText || a.getAttribute('aria-label') || '').trim(),
                href: a.href}));
  const root = document.querySelector('main') || document.body;
  return {title: document.title, meta, jsonLd, headings, links,
          text: root ? root.innerText : ''};
}
"""


@dataclass(frozen=True)
class Link:
    """A numbered link the policy can refer to by ``id``."""

    id: int
    text: str
    href: str


@dataclass
class Observation:
    """Simplified view of one page."""

    url: str
    title: str = ""
    text: str = ""
    headings: list[str] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    meta: dict[str, str] = field(default_factory=dict)
    json_ld: list[dict[str, Any]] = field(default_factory=list)

    def link(self, link_id: int) -> Link | None:
        """Return the link with ``link_id`` or None."""
        return next((lk for lk in self.links if lk.id == link_id), None)

    def to_prompt(self, max_links: int = 60, visited: frozenset[str] = frozenset()) -> str:
        """Render a compact text form for the LLM prompt; links in ``visited`` are flagged."""
        lines = [f"URL: {self.url}", f"TITLE: {self.title}"]
        if self.headings:
            lines.append("HEADINGS: " + " | ".join(self.headings[:10]))
        lines.append("TEXT:\n" + self.text)
        lines.append("LINKS:")
        lines += [
            f"[{lk.id}] {lk.text or '(no text)'} -> {lk.href}" + (" (ALREADY VISITED)" if lk.href in visited else "")
            for lk in self.links[:max_links]
        ]
        return "\n".join(lines)


def _parse_json_ld(blocks: list[str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for block in blocks:
        try:
            data = json.loads(block)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, dict):
            data = data.get("@graph", [data])
        if isinstance(data, list):
            items += [c for c in data if isinstance(c, dict)]
    return items


def observe(page: Any, max_text_chars: int = 4000) -> Observation:
    """Snapshot ``page`` (a Playwright sync ``Page``) into an Observation."""
    raw = page.evaluate(_SNAPSHOT_JS)
    links: list[Link] = []
    seen: set[str] = set()
    for item in raw["links"]:
        href = item["href"]
        if href in seen:
            continue
        seen.add(href)
        links.append(Link(id=len(links), text=" ".join(item["text"].split()), href=href))
    text = "\n".join(line.strip() for line in raw["text"].splitlines() if line.strip())
    return Observation(
        url=page.url,
        title=raw["title"],
        text=text[:max_text_chars],
        headings=raw["headings"],
        links=links,
        meta=raw["meta"],
        json_ld=_parse_json_ld(raw["jsonLd"]),
    )
