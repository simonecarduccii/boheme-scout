"""Extract artist cards from an observation.

Three interchangeable extractors:

* :class:`HeuristicExtractor` reads schema.org JSON-LD (``Person``, exhibition
  events, co-authored works) and Open Graph ``profile`` pages. Deterministic,
  offline, used by the tests and the baseline evaluation.
* :class:`OllamaExtractor` asks the local LLM, then canonicalizes the answer
  with the same vocabulary so scoring stays comparable.
* :class:`HybridExtractor` trusts structured data when a page has it and asks
  the LLM only about the rest (the default in LLM mode).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Any, Protocol

from .cards import ArtistCard
from .llm import LLMError, OllamaClient
from .observe import Observation
from .query import find_area, find_mediums, find_themes

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_HANDLE = re.compile(r"@[\w.]*\w")
_HANDLE_IN_TITLE = re.compile(r"\(@([\w.]+)\)")
_TITLE_SPLIT = re.compile(r"\s+(?:\(@|•|—|-|\|)\s*")
_COLLAB_HANDLE = re.compile(r"(?:in collaboration with|together with|with|feat\.?)\s+(@[\w.]*\w)", re.IGNORECASE)
_COLLAB_LINE = re.compile(r"^collaborations?:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
_EVENT_TYPES = {"Event", "ExhibitionEvent", "VisualArtsEvent"}


class Extractor(Protocol):
    """Anything that turns one observation into zero or more artist cards."""

    def extract(self, observation: Observation) -> list[ArtistCard]: ...


def _types(item: dict[str, Any]) -> set[str]:
    value = item.get("@type", [])
    return {value} if isinstance(value, str) else set(value)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _names(values: Any) -> list[str]:
    """Names from a list of strings or ``{"name": ...}`` objects."""
    out = []
    for value in _as_list(values):
        name = value.get("name") if isinstance(value, dict) else value
        if isinstance(name, str) and name.strip():
            out.append(name.strip())
    return out


def _location(person: dict[str, Any]) -> str:
    for key in ("homeLocation", "address"):
        place = person.get(key)
        if isinstance(place, dict):
            place = place.get("name") or place.get("addressLocality")
        if isinstance(place, str):
            area = find_area(place)
            if area:
                return area
    return ""


def _person_card(person: dict[str, Any], page_url: str, *, full_page: bool) -> ArtistCard | None:
    about = " ".join(str(v) for v in [*_as_list(person.get("jobTitle")), person.get("description", "")])
    themes_text = " ".join(str(v) for v in _as_list(person.get("knowsAbout"))) + " " + about
    card = ArtistCard.from_dict(
        {
            "name": person.get("name", ""),
            "links": [u for u in [person.get("url"), *_as_list(person.get("sameAs"))] if isinstance(u, str)],
            "medium": find_mediums(about),
            "themes": find_themes(themes_text),
            "area": _location(person) or (find_area(about) if full_page else ""),
            "public_contacts": [str(e).removeprefix("mailto:") for e in _as_list(person.get("email"))],
            "collaborations": _names(person.get("colleague")),
            "follows": _names(person.get("follows")),
        }
    )
    if card and full_page:
        card.primary = True
        if page_url not in card.links:
            card.links.insert(0, page_url)
    return card


def _following_block(text: str) -> list[str]:
    """Handles listed under a visible "Following" heading."""
    handles: list[str] = []
    inside = False
    for line in text.splitlines():
        if line.strip().lower() == "following":
            inside = True
        elif inside and line.strip().startswith("@"):
            handles.append(line.strip())
        elif inside:
            inside = False
    return handles


class HeuristicExtractor:
    """Rule-based extractor for structured data and profile pages."""

    def extract(self, observation: Observation) -> list[ArtistCard]:
        """Cards from JSON-LD people and events, or from an Open Graph profile page."""
        cards: list[ArtistCard] = []
        people = [i for i in observation.json_ld if "Person" in _types(i)]
        for person in people:
            card = _person_card(person, observation.url, full_page=len(people) == 1)
            if card:
                cards.append(card)
        for event in (i for i in observation.json_ld if _types(i) & _EVENT_TYPES):
            cards += self._from_event(event)
        if not people and observation.meta.get("og:type") == "profile":
            card = self._from_profile(observation)
            if card:
                cards.append(card)
        return cards

    @staticmethod
    def _from_event(event: dict[str, Any]) -> list[ArtistCard]:
        """Exhibitors become partial cards; co-authors of a featured work are collaborators."""
        cards: dict[str, ArtistCard] = {}
        for person in _as_list(event.get("performer")) + _as_list(event.get("contributor")):
            if isinstance(person, dict):
                card = _person_card(person, "", full_page=False)
                if card:
                    cards[card.name] = card
        for work in _as_list(event.get("workFeatured")):
            creators = _names(work.get("creator")) if isinstance(work, dict) else []
            for name in creators:
                card = cards.setdefault(name, ArtistCard(name=name))
                card.collaborations += [other for other in creators if other != name]
        return list(cards.values())

    @staticmethod
    def _from_profile(observation: Observation) -> ArtistCard | None:
        title = observation.meta.get("og:title") or observation.title
        name = _TITLE_SPLIT.split(title, maxsplit=1)[0].strip()
        # Visible page text only: og:description on social sites is boilerplate
        # ("photos and videos") that would pollute medium detection.
        bio = observation.text
        plain = _HANDLE.sub(" ", bio)  # "@luca.bianchi.archive" is not a theme
        handle = _HANDLE_IN_TITLE.search(title)
        contacts = _EMAIL.findall(bio)
        contacts += [lk.href.removeprefix("mailto:") for lk in observation.links if lk.href.startswith("mailto:")]
        links = [observation.url] + [
            lk.href for lk in observation.links if re.search(r"\b(portfolio|website|site)\b", lk.text, re.IGNORECASE)
        ]
        collaborations = _COLLAB_HANDLE.findall(bio)
        for line in _COLLAB_LINE.findall(observation.text):
            collaborations += [part.strip() for part in line.split(",")]
        card = ArtistCard.from_dict(
            {
                "name": name,
                "links": links,
                "medium": find_mediums(plain),
                "themes": find_themes(plain),
                "area": find_area(plain),
                "public_contacts": contacts,
                "collaborations": collaborations,
                "follows": _following_block(observation.text),
                "handles": [f"@{handle.group(1)}"] if handle else [],
            }
        )
        if card is not None:
            card.primary = True  # an Open Graph profile page is about exactly this artist
        return card


_EXTRACT_PROMPT = """You extract facts about visual artists from ONE public web page.
Only report what the page states. Do not guess. If the page is not about specific artists, return {{"artists": []}}.
Return JSON: {{"artists": [{{"name": str, "links": [url], "medium": [str], "themes": [str],
"area": "city where the artist is based", "public_contacts": [publicly listed email or contact URL],
"collaborations": [names or @handles of artists they made work with],
"follows": [@handles under a visible Following list]}}]}}

PAGE:
{page}"""


class OllamaExtractor:
    """LLM-backed extractor with vocabulary canonicalization."""

    def __init__(self, client: OllamaClient) -> None:
        self.client = client

    def extract(self, observation: Observation) -> list[ArtistCard]:
        """Ask the model; an unreachable model or a malformed reply yields no cards."""
        try:
            payload = self.client.generate_json(_EXTRACT_PROMPT.format(page=observation.to_prompt()))
        except LLMError:
            return []
        items = payload.get("artists", [])
        return list(self._normalize(items if isinstance(items, list) else [], observation.url))

    @staticmethod
    def _normalize(items: Iterable[Any], page_url: str) -> Iterator[ArtistCard]:
        for raw in items:
            card = ArtistCard.from_dict(raw) if isinstance(raw, dict) else None
            if card is None:
                continue
            card.medium = find_mediums(" ".join(card.medium)) or card.medium
            card.themes = find_themes(" ".join(card.themes)) or card.themes
            card.area = find_area(card.area) or card.area
            if page_url not in card.links:
                card.links.insert(0, page_url)
            yield card


class HybridExtractor:
    """Structured data first; the LLM reads only what structured data cannot answer.

    * Pages with schema.org ``Person`` or exhibition JSON-LD are parsed by the
      heuristic extractor alone: the markup is authoritative and no model call
      is spent on it.
    * On other pages the LLM reads the visible text. The heuristic card of an
      Open Graph profile page is placed first, so its fields win when
      :class:`~agent.cards.CardBook` merges the two, and a profile the model
      overlooks is not lost.
    """

    def __init__(self, client: OllamaClient, heuristic: HeuristicExtractor | None = None) -> None:
        self.llm = OllamaExtractor(client)
        self.heuristic = heuristic or HeuristicExtractor()
        self.llm_calls = 0

    def extract(self, observation: Observation) -> list[ArtistCard]:
        """Heuristic cards, plus LLM cards when the page has no structured artist data."""
        cards = self.heuristic.extract(observation)
        if any(_types(item) & (_EVENT_TYPES | {"Person"}) for item in observation.json_ld):
            return cards
        self.llm_calls += 1
        return cards + self.llm.extract(observation)
