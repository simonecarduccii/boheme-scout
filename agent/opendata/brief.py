"""Turn an open-call brief (Italian or English, free text or "Field: value" lines) into a scoring profile.

What is read, and from where:

* **theme**: a ``Tema:`` / ``Theme:`` line (else the title); ``Parole chiave:`` / ``Keywords:`` give
  extra theme keywords (write them in English too: Wikidata descriptions are in English);
* **disciplines**: a fixed bilingual vocabulary (fotografia/photography, video, installazione...);
* **area**: Italy, Italian cities and regions, Europe; "internazionale" means no place criterion;
* **age / career**: "under 35", "fino a 35 anni", "nati dopo il 1990", "emergenti", "mid-career".

Everything the parser understood is returned in :class:`BriefSummary`, so editors can check it.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from .affinity import EditorialProfile, Facet

# discipline label -> (words that reveal it in a brief, keywords that reveal it in an artist record)
DISCIPLINES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "photography": (("fotograf", "photograph"), ("photograph",)),
    "video and moving image": (
        ("video", "immagine in movimento", "immagini in movimento", "moving image", "film sperimental", "artist film"),
        ("video", "moving image", "experimental film"),
    ),
    "installation": (("installazion", "installation"), ("installation",)),
    "performance": (("performance", "performativ"), ("performance art", "performance artist")),
    "painting": (("pittura", "pittor", "painting", "painter"), ("painter", "painting")),
    "sculpture": (("scultur", "sculpt"), ("sculpt",)),
    "drawing and illustration": (
        ("disegno", "illustrazion", "drawing", "illustrat"),
        ("illustrat", "draft", "drawing"),
    ),
    "new media": (
        (
            "nuovi media",
            "new media",
            "arte digitale",
            "digital art",
            "multimedia",
            "net art",
            "intelligenza artificiale",
        ),
        ("new media", "multimedia", "digital art", "digital artist", "net art"),
    ),
    "sound": (("sound art", "arte sonora", "suono", "sonor"), ("sound art", "sound artist")),
    "textile": (("tessil", "textile", "fibre art", "fiber art"), ("textile", "fiber artist")),
    "ceramics": (("ceramic",), ("ceramic",)),
    "comics": (("fumett", "graphic novel", "comic"), ("comic",)),
    "printmaking": (("incision", "stampa d'arte", "printmak"), ("printmaker", "engraver")),
}

DISCIPLINES_IT = {
    "photography": "fotografia",
    "video and moving image": "video e immagine in movimento",
    "installation": "installazione",
    "performance": "performance",
    "painting": "pittura",
    "sculpture": "scultura",
    "drawing and illustration": "disegno e illustrazione",
    "new media": "nuovi media",
    "sound": "arte sonora",
    "textile": "arte tessile",
    "ceramics": "ceramica",
    "comics": "fumetto",
    "printmaking": "incisione e stampa",
}

# Italian name -> English label used by Wikidata
CITIES = {
    "torino": "turin", "milano": "milan", "roma": "rome", "napoli": "naples", "firenze": "florence",
    "venezia": "venice", "genova": "genoa", "bologna": "bologna", "palermo": "palermo", "bari": "bari",
    "catania": "catania", "verona": "verona", "padova": "padua", "trieste": "trieste", "cagliari": "cagliari",
}  # fmt: skip
REGIONS = (
    "piemonte", "lombardia", "veneto", "liguria", "emilia", "toscana", "lazio", "campania", "puglia", "sicilia",
    "sardegna", "calabria", "marche", "umbria", "abruzzo", "friuli", "trentino", "basilicata", "molise",
    "valle d'aosta",
)  # fmt: skip
EUROPE = (
    "france", "french", "germany", "german", "spain", "spanish", "portugal", "portuguese", "switzerland", "swiss",
    "austria", "austrian", "belgium", "belgian", "netherlands", "dutch", "greece", "greek", "poland", "polish",
    "denmark", "danish", "sweden", "swedish", "norway", "norwegian", "finland", "finnish", "ireland", "irish",
    "united kingdom", "british", "czech", "slovenia", "slovenian", "croatia", "croatian", "hungary", "hungarian",
    "romania", "romanian", "bulgaria", "bulgarian", "serbia", "serbian", "albania", "albanian", "malta", "maltese",
    "luxembourg", "estonia", "latvia", "lithuania", "slovak",
)  # fmt: skip

FIELD_NAMES = {
    "title": ("titolo", "title", "open call"),
    "theme": ("tema", "theme", "topic"),
    "keywords": ("parole chiave", "keywords", "keyword"),
    "disciplines": ("discipline", "disciplines", "linguaggi", "media", "medium", "ambiti"),
    "area": ("area", "territorio", "residenza", "location", "region", "where", "provenienza"),
    "eligibility": ("età", "eta", "age", "requisiti", "eligibility", "carriera", "career", "chi può partecipare"),
}
STOPWORDS = {
    "della", "delle", "degli", "dello", "nella", "nelle", "negli", "sulla", "sulle", "come", "sono", "about",
    "their", "which", "where", "these", "those", "with", "from", "that", "this", "open", "call", "artisti",
    "artiste", "artists", "progetti", "projects", "lavori", "opere", "works", "tema", "theme",
}  # fmt: skip

_FIELD_LINE = re.compile(r"^\s*[-*#]*\s*\**([^:\n]{2,40}?)\**\s*:\s*(.+)$")


@dataclass
class BriefSummary:
    title: str = ""
    theme: str = ""
    theme_keywords: list[str] = field(default_factory=list)
    disciplines: list[str] = field(default_factory=list)
    area: list[str] = field(default_factory=list)
    born_from: int | None = None
    born_to: int | None = None
    career: str = ""
    text: str = ""

    @property
    def query(self) -> str:
        """Text used to embed the brief's theme."""
        return "; ".join(part for part in (self.theme, ", ".join(self.theme_keywords)) if part)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("text")
        return data


def read_brief(value: str) -> str:
    """``value`` is a path to a text/Markdown file, or the brief itself."""
    path = Path(value)
    try:
        if len(value) < 4096 and path.is_file():
            return path.read_text(encoding="utf-8")
    except OSError:  # pragma: no cover - e.g. a name too long for the filesystem
        pass
    return value


def _fields(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in text.splitlines():
        match = _FIELD_LINE.match(line)
        if not match:
            continue
        key = match.group(1).strip().lower()
        for name, aliases in FIELD_NAMES.items():
            if key in aliases and name not in found:
                found[name] = match.group(2).strip().strip("*_ ").strip()
    return found


def _title(text: str, fields: dict[str, str]) -> str:
    if "title" in fields:
        return fields["title"]
    for line in text.splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped:
            return stripped[:120]
    return ""


def _keywords(text: str) -> list[str]:
    words = re.findall(r"[a-zàèéìòù']{5,}", text.lower())
    out: dict[str, None] = {}
    for word in words:
        if word not in STOPWORDS:
            out.setdefault(word, None)
    return list(out)[:8]


def _age(text: str, today: date) -> tuple[int | None, int | None, str]:
    low = text.lower()
    year = today.year
    patterns = (
        r"(?:under|under the age of|no older than)\s*(\d{2})\b",
        r"(?:fino a|entro i|non superiore a|massimo|max|up to)\s*(\d{2})\s*(?:anni|years)",
        r"(?:età|eta|age)[^.\n\d]{0,25}(\d{2})\s*(?:anni|years)",
    )
    for pattern in patterns:
        match = re.search(pattern, low)
        if match:
            age = int(match.group(1))
            return year - age, None, f"up to {age} years old"
    born_after = r"(?:nat[ieoa]|born)\s+(?:dopo il|dal|nel o dopo il|after|from|in or after|since)\s+"
    match = re.search(born_after + r"(?:\d{1,2}\s+[a-z]+\s+)?(\d{4})", low)  # "dopo il 22 aprile 1991"
    if match:
        return int(match.group(1)), None, f"born from {match.group(1)}"
    if re.search(r"mid[- ]career|metà carriera|carriera avviata|established", low):
        return year - 60, year - 35, "mid-career"
    if re.search(r"emergent|early[- ]career|giovani artist|young artist|inizio carriera", low):
        return year - 40, None, "emerging (assumed: under 40)"
    return None, None, ""


def _area(text: str) -> tuple[list[Facet], list[str]]:
    low = text.lower()
    if re.search(r"internazional|international|worldwide|tutto il mondo|any nationality", low) and "itali" not in low:
        return [], ["international (no place criterion)"]
    facets: list[Facet] = []
    labels: list[str] = []
    for it_name, en_name in CITIES.items():
        if re.search(rf"\b{it_name}\b|\b{en_name}\b", low):
            facets.append(Facet(it_name.capitalize(), (it_name, en_name), 1.0))
            labels.append(it_name.capitalize())
    regions = [r for r in REGIONS if r in low]
    italy = "itali" in low or bool(regions) or bool(facets)
    if italy:
        facets.append(Facet("Italy", ("italy", "italian"), 0.8 if labels else 1.0, "Italia"))
        labels.extend(r.capitalize() for r in regions)
        labels.append("Italy")
    if "europ" in low:
        facets.append(
            Facet("Europe", EUROPE + (() if italy else ("italy", "italian")), 0.5 if italy else 1.0, "Europa")
        )
        labels.append("Europe")
    return facets, labels


def parse_brief(text: str, *, today: date | None = None) -> tuple[EditorialProfile, BriefSummary]:
    today = today or date.today()
    fields = _fields(text)
    title = _title(text, fields)
    theme = fields.get("theme", title)
    keywords = (
        [k.strip().lower() for k in re.split(r"[,;/]", fields["keywords"]) if k.strip()] if "keywords" in fields else []
    )
    theme_keywords = keywords or _keywords(theme)
    disc_text = fields.get("disciplines", text).lower()
    disciplines = [label for label, (brief_words, _) in DISCIPLINES.items() if any(w in disc_text for w in brief_words)]
    media = [Facet(label, DISCIPLINES[label][1], 1.0, DISCIPLINES_IT[label]) for label in disciplines]
    places, area = _area(fields.get("area", text))
    born_from, born_to, career = _age(fields.get("eligibility", text), today)
    weights = {
        # the theme is what makes a call specific: it weighs as much as discipline, place and age together
        "media": 0.25 if media else 0.0,
        "place": 0.15 if places else 0.0,
        "generation": 0.15 if (born_from or born_to) else 0.0,
        "theme": 0.4 if (theme_keywords or theme) else 0.0,
        "network": 0.05,
    }
    profile = EditorialProfile(
        name=f"Open call: {title}" if title else "Open call",
        statement=text.strip(),
        weights=weights,
        media=media,
        places=places,
        born_from=born_from,
        born_to=born_to,
        soft_years=2,  # one year of tolerance: age limits are usually checked at the deadline
        theme_keywords=tuple(theme_keywords),
        min_score=0.2,
    )
    summary = BriefSummary(title, theme, theme_keywords, disciplines, area, born_from, born_to, career, text.strip())
    return profile, summary
