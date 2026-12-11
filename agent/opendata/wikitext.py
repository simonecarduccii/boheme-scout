"""Long text about an artist: the lead of their Wikipedia article (when there is one).

* Which article: a QLever SPARQL query maps Wikidata items to their English/Italian
  Wikipedia articles (``schema:about``) and also returns the Italian description and
  "work period (start)" (P2031), used by the date checks.
* The article itself is read as a normal page, ``https://<lang>.wikipedia.org/wiki/<title>``:
  Wikipedia's robots.txt allows ``/wiki/`` pages but disallows ``/w/api.php`` and
  ``/api/``, so the API is not used. Requests go through :class:`PoliteClient`
  (robots.txt, >= 1 s between requests, disk cache). Wikipedia text is CC BY-SA 4.0:
  it is used to score and quoted in short excerpts with a link to the source.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import unquote

from .http import FetchError, PoliteClient, RobotsDisallowed
from .wikidata import ENDPOINT, PREFIXES, qid, run_query

LANGS = ("en", "it")

INFO_QUERY = """SELECT ?item ?enArticle ?itArticle ?itDesc ?workStart WHERE {{
  VALUES ?item {{ {values} }}
  OPTIONAL {{ ?enArticle schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> }}
  OPTIONAL {{ ?itArticle schema:about ?item ; schema:isPartOf <https://it.wikipedia.org/> }}
  OPTIONAL {{ ?item schema:description ?itDesc . FILTER(LANG(?itDesc) = "it") }}
  OPTIONAL {{ ?item wdt:P2031 ?workStart }}
}}"""


@dataclass
class ArticleInfo:
    qid: str
    urls: dict[str, str]  # lang -> article URL
    description_it: str = ""
    work_start: int | None = None


@dataclass
class ArtistText:
    text: str
    source: str  # "Wikipedia (en)" | "Wikidata"
    url: str = ""
    description_it: str = ""
    work_start: int | None = None


def _year(value: str) -> int | None:
    match = re.match(r"-?\d{1,4}", value)
    return int(match.group(0)) if match else None


def fetch_article_info(client: PoliteClient, qids: Sequence[str], *, batch: int = 200) -> dict[str, ArticleInfo]:
    out: dict[str, ArticleInfo] = {}
    for start in range(0, len(qids), batch):
        chunk = [q for q in qids[start : start + batch] if re.fullmatch(r"Q\d+", q)]
        if not chunk:
            continue
        query = PREFIXES + INFO_QUERY.format(values=" ".join(f"wd:{q}" for q in chunk))
        for row in run_query(client, query, ENDPOINT):
            item = qid(row["item"])
            info = out.setdefault(item, ArticleInfo(item, {}))
            for lang in LANGS:
                url = row.get(f"{lang}Article", "")
                if url:
                    info.urls.setdefault(lang, url)
            info.description_it = info.description_it or row.get("itDesc", "")
            start_year = _year(row.get("workStart", ""))
            if start_year is not None and (info.work_start is None or start_year < info.work_start):
                info.work_start = start_year
    return out


class _LeadParser(HTMLParser):
    """Text of the article's paragraphs, without footnote markers, styles or tables."""

    _SKIP = frozenset({"sup", "style", "script", "table", "figure"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[str] = []
        self._in_p = 0
        self._skip = 0
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip += 1
        elif tag == "p":
            self._in_p += 1
            self._buffer = []

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        elif tag == "p" and self._in_p:
            self._in_p -= 1
            text = " ".join("".join(self._buffer).split())
            if len(text) > 30:
                self.paragraphs.append(text)

    def handle_data(self, data: str) -> None:
        if self._in_p and not self._skip:
            self._buffer.append(data)


def lead_text(html: str, *, max_paragraphs: int = 6, max_chars: int = 3000) -> str:
    parser = _LeadParser()
    parser.feed(html)
    text = "\n".join(parser.paragraphs[:max_paragraphs])
    return re.sub(r"\[\d+\]", "", text)[:max_chars]


def article_title(url: str) -> str:
    return unquote(url.rsplit("/wiki/", 1)[-1]).replace("_", " ")


def collect_texts(
    client: PoliteClient, items: Iterable[tuple[str, str]], *, langs: Sequence[str] = LANGS
) -> dict[str, ArtistText]:
    """``items`` are (artist id, fallback text) pairs; Wikidata artists get their Wikipedia lead when available."""
    items = list(items)
    qids = [key.split(":", 1)[1] for key, _ in items if key.startswith("wikidata:")]
    try:
        infos = fetch_article_info(client, qids) if qids else {}
    except (RobotsDisallowed, FetchError, RuntimeError):
        infos = {}  # offline or endpoint down: fall back to the descriptions
    out: dict[str, ArtistText] = {}
    for key, fallback in items:
        info = infos.get(key.split(":", 1)[1]) if key.startswith("wikidata:") else None
        text, source, url = "", "", ""
        for lang in langs:
            if info is None or lang not in info.urls:
                continue
            try:
                response = client.get(info.urls[lang], accept="text/html")
            except (RobotsDisallowed, FetchError):
                continue
            if response.status == 200:
                text = lead_text(response.body.decode("utf-8", errors="replace"))
                if text:
                    source, url = f"Wikipedia ({lang})", info.urls[lang]
                    break
        if not text:
            text, source = fallback, "Wikidata"
        out[key] = ArtistText(
            text,
            source,
            url,
            info.description_it if info else "",
            info.work_start if info else None,
        )
    return out
