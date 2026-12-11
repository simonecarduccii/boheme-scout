"""Getty ULAN (Union List of Artist Names) records, read one by one as Linked Art JSON.

The old Getty SPARQL endpoint is retired; each ULAN subject is published at
``https://vocab.getty.edu/ulan/<id>.json``. vocab.getty.edu has no robots.txt
exclusions (404) and the data is released under ODC-By 1.0.

Only professional facts are kept: names, birth/death years, birthplace,
nationality, roles and professional relations. Family relations (parent,
sibling, spouse...) and sex are dropped on purpose.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from .http import PoliteClient
from .records import ArtistRecord, Relation

RECORD_URL = "https://vocab.getty.edu/ulan/{id}.json"

# ULAN associative relations worth a graph edge (suffix of gvp:ulanNNNN_<name>).
PROFESSIONAL_RELATIONS = {
    "collaborated_with": "collaborated_with",
    "member_of": "member_of",
    "founder_of": "member_of",
    "student_of": "student_of",
    "teacher_of": "teacher_of",
    "apprentice_of": "student_of",
    "assisted_by": "collaborated_with",
    "assistant_of": "collaborated_with",
    "worked_with": "collaborated_with",
    "associate_of": "collaborated_with",
    "influenced": "influenced",
    "influenced_by": "influenced",
}

_NATIONALITY = "http://vocab.getty.edu/aat/300379842"
_ROLE = "http://vocab.getty.edu/aat/300435108"
_PERSON_TYPES = {"http://vocab.getty.edu/aat/300024979"}  # "people (agents)"


def _year(timespan: dict[str, Any] | None, *, end: bool = False) -> int | None:
    if not timespan:
        return None
    value = str(timespan.get("end_of_the_end" if end else "begin_of_the_begin") or "")
    sign = -1 if value.startswith("-") else 1
    digits = value.lstrip("-").split("-", 1)[0]
    return sign * int(digits) if digits.isdigit() else None


def _swap(label: str) -> str:
    """ULAN preferred terms are "Surname, Given"; display them as "Given Surname"."""
    if label.count(",") == 1:
        surname, given = (part.strip() for part in label.split(","))
        if surname and given:
            return f"{given} {surname}"
    return label


def _types(node: dict[str, Any]) -> set[str]:
    return {str(c.get("id", "")) for c in node.get("classified_as", []) if isinstance(c, dict)}


def parse_record(data: dict[str, Any], *, current_year: int = 2026) -> ArtistRecord:
    ulan_id = str(data.get("id", "")).rsplit("/", 1)[-1]
    preferred = str(data.get("_label", ""))
    aliases: list[str] = []
    for ident in data.get("identified_by", []):
        if ident.get("type") != "Name":
            continue
        content = str(ident.get("content", "")).strip()
        if content and content != preferred and _swap(content) != _swap(preferred) and _swap(content) not in aliases:
            aliases.append(_swap(content))
    nationalities: list[str] = []
    occupations: list[str] = []
    for node in data.get("classified_as", []):
        kinds = _types(node)
        label = str(node.get("_label", ""))
        if _NATIONALITY in kinds:
            nationalities.append(label.replace("(modern)", "").strip())
        elif _ROLE in kinds:
            occupations.append(label)
    born = data.get("born") or {}
    died = data.get("died") or {}
    death_year = _year(died.get("timespan"), end=True)
    if death_year is not None and death_year > current_year:
        death_year = None  # ULAN uses a far-future placeholder for living artists
    places = born.get("took_place_at") or []
    relations: list[Relation] = []
    for assignment in data.get("attributed_by", []):
        prop = str(assignment.get("assigned_property", ""))
        code, _, name = prop.removeprefix("gvp:ulan").partition("_")
        kind = PROFESSIONAL_RELATIONS.get(name) if prop.startswith("gvp:ulan") else None
        if kind is None or (code.isdigit() and 1500 <= int(code) < 1600):  # 15xx = family relations
            continue
        for target in assignment.get("assigned", []):
            target_id = str(target.get("id", "")).rsplit("/", 1)[-1]
            if target_id:
                relations.append(Relation(kind, f"ulan:{target_id}", _swap(str(target.get("_label", "")))))
    description = ""
    for ref in data.get("referred_to_by", []):
        if any("300435416" in t for t in _types(ref)):  # "biography statement"
            description = str(ref.get("content", ""))
            break
    return ArtistRecord(
        source="ulan",
        source_id=ulan_id,
        name=_swap(preferred),
        aliases=aliases,
        description=description,
        birth_year=_year(born.get("timespan")),
        death_year=death_year,
        birth_place=str(places[0].get("_label", "")) if places else "",
        nationalities=nationalities,
        occupations=occupations,
        relations=relations,
    )


def fetch_records(
    client: PoliteClient,
    ids: Iterable[str],
    *,
    log: Callable[[str], None] = lambda _msg: None,
) -> list[ArtistRecord]:
    records: list[ArtistRecord] = []
    ids = list(ids)
    for index, ulan_id in enumerate(ids, 1):
        response = client.get(RECORD_URL.format(id=ulan_id), accept="application/ld+json, application/json")
        if response.status == 200:
            records.append(parse_record(response.json()))
        else:
            log(f"ulan {ulan_id}: HTTP {response.status}")
        if index % 100 == 0:
            log(f"ulan: {index}/{len(ids)} (network requests: {client.requests_sent}, cache hits: {client.cache_hits})")
    return records
