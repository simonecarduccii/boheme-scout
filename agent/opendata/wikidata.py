"""Contemporary visual artists from Wikidata, through the QLever SPARQL mirror.

Why QLever: ``query.wikidata.org/robots.txt`` disallows ``/sparql`` and
``www.wikidata.org/robots.txt`` disallows ``/w/api.php``, so this tool does not
call them. QLever (University of Freiburg, https://qlever.dev) serves a full,
regularly refreshed Wikidata index with a public SPARQL endpoint whose robots.txt
does not exclude it. Wikidata data is CC0.

One SPARQL query per property keeps every result small and flat; rows are then
merged by item into :class:`ArtistRecord`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from .http import PoliteClient
from .records import ArtistRecord, Relation

ENDPOINT = "https://qlever.dev/api/wikidata"

PREFIXES = """PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX schema: <http://schema.org/>
PREFIX wikibase: <http://wikiba.se/ontology#>
"""

# Humans whose occupation is (a subclass of) "visual artist" (Q3391743), born from ``min_year``.
SCOPE = """?item wdt:P31 wd:Q5 ; wdt:P106/wdt:P279* wd:Q3391743 ; wdt:P569 ?birth .
  FILTER(YEAR(?birth) >= {min_year})"""

LABEL_LANGS = ("en", "it", "mul")

BASE_QUERY = """SELECT ?item (SAMPLE(?lab) AS ?label) (SAMPLE(?desc) AS ?description) (MIN(?birth) AS ?born)
  (MIN(?death) AS ?died) (SAMPLE(?links) AS ?sitelinks) (SAMPLE(?site) AS ?website) (SAMPLE(?u) AS ?ulan) WHERE {{
  {scope}
  ?item rdfs:label ?lab . FILTER(LANG(?lab) = "en" || LANG(?lab) = "it" || LANG(?lab) = "mul")
  OPTIONAL {{ ?item schema:description ?desc . FILTER(LANG(?desc) = "en") }}
  OPTIONAL {{ ?item wdt:P570 ?death }}
  OPTIONAL {{ ?item wikibase:sitelinks ?links }}
  OPTIONAL {{ ?item wdt:P856 ?site }}
  OPTIONAL {{ ?item wdt:P245 ?u }}
}} GROUP BY ?item"""

# property -> (relation kind or record field, extra pattern binding ?value / ?valueLabel)
VALUE_QUERIES: dict[str, str] = {
    "aliases": """SELECT DISTINCT ?item ?valueLabel WHERE {{ {scope}
  ?item skos:altLabel ?valueLabel . FILTER(LANG(?valueLabel) = "en" || LANG(?valueLabel) = "it") }}""",
    "occupations": """SELECT DISTINCT ?item ?value ?valueLabel WHERE {{ {scope}
  ?item wdt:P106 ?value . ?value rdfs:label ?valueLabel . FILTER(LANG(?valueLabel) = "en") }}""",
    "countries": """SELECT DISTINCT ?item ?value ?valueLabel ?demonym WHERE {{ {scope}
  ?item wdt:P27 ?value . ?value rdfs:label ?valueLabel . FILTER(LANG(?valueLabel) = "en")
  OPTIONAL {{ ?value wdt:P1549 ?demonym . FILTER(LANG(?demonym) = "en") }} }}""",
    "birth_place": """SELECT DISTINCT ?item ?value ?valueLabel WHERE {{ {scope}
  ?item wdt:P19 ?value . ?value rdfs:label ?valueLabel . FILTER(LANG(?valueLabel) = "en") }}""",
    "movement": """SELECT DISTINCT ?item ?value ?valueLabel WHERE {{ {scope}
  ?item wdt:P135 ?value . ?value rdfs:label ?valueLabel . FILTER(LANG(?valueLabel) = "en") }}""",
    "represented_by": """SELECT DISTINCT ?item ?value ?valueLabel WHERE {{ {scope}
  ?item wdt:P1875 ?value . ?value rdfs:label ?valueLabel . FILTER(LANG(?valueLabel) = "en") }}""",
    "exhibited_at": """SELECT DISTINCT ?item ?value ?valueLabel WHERE {{ {scope}
  ?item wdt:P608 ?value . ?value rdfs:label ?valueLabel . FILTER(LANG(?valueLabel) = "en") }}""",
    "member_of": """SELECT DISTINCT ?item ?value ?valueLabel WHERE {{ {scope}
  ?item wdt:P463 ?value . ?value rdfs:label ?valueLabel . FILTER(LANG(?valueLabel) = "en") }}""",
    "student_of": """SELECT DISTINCT ?item ?value ?valueLabel WHERE {{ {scope}
  ?item wdt:P1066 ?value . ?value rdfs:label ?valueLabel . FILTER(LANG(?valueLabel) = "en") }}""",
}

RELATION_KINDS = ("movement", "represented_by", "exhibited_at", "member_of", "student_of")


def build_query(template: str, min_year: int) -> str:
    return PREFIXES + template.format(scope=SCOPE.format(min_year=int(min_year)))


def bindings(payload: dict[str, Any]) -> list[dict[str, str]]:
    """Flatten SPARQL JSON results to ``[{var: value}]``."""
    return [{k: v.get("value", "") for k, v in row.items()} for row in payload.get("results", {}).get("bindings", [])]


def qid(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


def _year(value: str) -> int | None:
    """Year of an xsd:dateTime literal; handles negative years and returns None on junk."""
    text = value.strip()
    sign = -1 if text.startswith("-") else 1
    digits = text.lstrip("+-").split("-", 1)[0]
    return sign * int(digits) if digits.isdigit() else None


def records_from_rows(base: Iterable[dict[str, str]], values: dict[str, list[dict[str, str]]]) -> list[ArtistRecord]:
    records: dict[str, ArtistRecord] = {}
    for row in base:
        item = qid(row["item"])
        if not row.get("label"):
            continue
        record = ArtistRecord(
            source="wikidata",
            source_id=item,
            name=row["label"],
            description=row.get("description", ""),
            birth_year=_year(row.get("born", "")),
            death_year=_year(row["died"]) if row.get("died") else None,
            popularity=int(row["sitelinks"]) if row.get("sitelinks", "").isdigit() else 0,
            website=row.get("website", ""),
        )
        if row.get("ulan"):
            record.external_ids["ulan"] = row["ulan"]
        records[item] = record
    for prop, rows in values.items():
        for row in rows:
            found = records.get(qid(row.get("item", "")))
            if found is None:
                continue
            record = found
            label = row.get("valueLabel", "")
            if prop == "aliases":
                if label and label != record.name and label not in record.aliases:
                    record.aliases.append(label)
            elif prop == "occupations":
                if label not in record.occupations:
                    record.occupations.append(label)
            elif prop == "countries":
                if label and label not in record.countries:
                    record.countries.append(label)
                demonym = row.get("demonym", "")
                if demonym and demonym not in record.nationalities:
                    record.nationalities.append(demonym)
            elif prop == "birth_place":
                record.birth_place = record.birth_place or label
            elif prop in RELATION_KINDS:
                target = f"wikidata:{qid(row.get('value', ''))}"
                if not any(r.kind == prop and r.target_id == target for r in record.relations):
                    record.relations.append(Relation(prop, target, label))
    return sorted(records.values(), key=lambda r: r.source_id)


def run_query(client: PoliteClient, query: str, endpoint: str = ENDPOINT) -> list[dict[str, str]]:
    response = client.post_form(endpoint, {"query": query}, accept="application/sparql-results+json")
    if response.status != 200:
        raise RuntimeError(f"SPARQL endpoint answered {response.status}: {response.body[:300]!r}")
    return bindings(response.json())


def fetch_artists(
    client: PoliteClient,
    *,
    min_year: int = 1960,
    endpoint: str = ENDPOINT,
    log: Callable[[str], None] = lambda _msg: None,
) -> list[ArtistRecord]:
    base = run_query(client, build_query(BASE_QUERY, min_year), endpoint)
    log(f"wikidata: {len(base)} artists")
    values: dict[str, list[dict[str, str]]] = {}
    for prop, template in VALUE_QUERIES.items():
        values[prop] = run_query(client, build_query(template, min_year), endpoint)
        log(f"wikidata: {prop}: {len(values[prop])} rows")
    return records_from_rows(base, values)
