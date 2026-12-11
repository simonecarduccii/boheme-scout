"""Download step: Wikidata artists, then a sample of their Getty ULAN records."""

from __future__ import annotations

from collections.abc import Callable

from . import ulan, wikidata
from .http import PoliteClient
from .matching import normalize_name
from .paths import DataPaths
from .records import ArtistRecord, load_jsonl, save_jsonl
from .sample import sample


def ulan_ids_to_fetch(artists: list[ArtistRecord], n: int) -> list[str]:
    """A deterministic sample of the ULAN ids that Wikidata links to (P245)."""
    return sample((a.external_ids["ulan"] for a in artists if "ulan" in a.external_ids), n)


def fetch_all(
    paths: DataPaths,
    client: PoliteClient,
    *,
    min_year: int = 1960,
    ulan_sample: int = 2000,
    refresh_wikidata: bool = False,
    log: Callable[[str], None] = print,
) -> tuple[int, int]:
    if refresh_wikidata or not paths.wikidata.exists():
        artists = wikidata.fetch_artists(client, min_year=min_year, log=log)
        save_jsonl(artists, paths.wikidata)
    else:
        artists = load_jsonl(paths.wikidata)
    log(f"wikidata: {len(artists)} artists in {paths.wikidata}")
    ids = ulan_ids_to_fetch(artists, ulan_sample)
    log(f"ulan: fetching {len(ids)} records (1 request/s, cached in {paths.cache})")
    records = ulan.fetch_records(client, ids, log=log)
    save_jsonl(records, paths.ulan)
    log(f"ulan: {len(records)} records in {paths.ulan}")
    return len(artists), len(records)


ALL_ULAN_LINKS_QUERY = """SELECT ?item (SAMPLE(?l) AS ?label) (SAMPLE(?u) AS ?ulan) WHERE {
  ?item wdt:P245 ?u ; wdt:P31 wd:Q5 ; rdfs:label ?l . FILTER(LANG(?l) = "en")
} GROUP BY ?item"""

PERSON_RELATIONS = ("collaborated_with", "student_of", "teacher_of", "influenced")


def choose_distractors(
    pool: list[ArtistRecord],
    in_scope_ulan: set[str],
    linked_elsewhere: dict[str, tuple[str, str]],
    n: int,
) -> dict[str, str]:
    """ULAN ids that are *not* any in-scope artist, ranked hardest first. Returns id -> owner QID ("" if unknown).

    1. exact namesakes of pool artists (same normalised name), owned by an out-of-scope Wikidata item;
    2. other people sharing a pool artist's surname, same ownership rule;
    3. people a pool artist is professionally related to in ULAN.
    """
    names = {normalize_name(r.name) for r in pool}
    surnames = {normalize_name(r.name).split()[-1] for r in pool if normalize_name(r.name)}
    pool_ids = {r.source_id for r in pool}
    exact: list[str] = []
    same_surname: list[str] = []
    for ulan_id, (_qid, label) in linked_elsewhere.items():
        if ulan_id in in_scope_ulan or ulan_id in pool_ids:
            continue
        norm = normalize_name(label)
        if norm in names:
            exact.append(ulan_id)
        elif norm and norm.split()[-1] in surnames:
            same_surname.append(ulan_id)
    related = (
        {
            rel.target_id.split(":", 1)[1]
            for r in pool
            for rel in r.relations
            if rel.kind in PERSON_RELATIONS and rel.target_id.startswith("ulan:")
        }
        - in_scope_ulan
        - pool_ids
    )
    chosen: list[str] = []
    for group in (sample(exact, n), sample(related, n), sample(same_surname, n)):
        chosen.extend(i for i in group if i not in chosen)
    return {i: linked_elsewhere.get(i, ("", ""))[0] for i in chosen[:n]}


def fetch_distractors(
    paths: DataPaths, client: PoliteClient, *, n: int = 600, log: Callable[[str], None] = print
) -> int:
    """Download ULAN-only distractors for the matching evaluation into ``data/raw/ulan_distractors.jsonl``."""
    wikidata_records = load_jsonl(paths.wikidata)
    pool = load_jsonl(paths.ulan)
    in_scope = {a.external_ids["ulan"] for a in wikidata_records if "ulan" in a.external_ids}
    rows = wikidata.run_query(client, wikidata.PREFIXES + ALL_ULAN_LINKS_QUERY)
    linked = {row["ulan"]: (wikidata.qid(row["item"]), row.get("label", "")) for row in rows if row.get("ulan")}
    log(f"distractors: {len(linked)} ULAN ids linked from any Wikidata human")
    chosen = choose_distractors(pool, in_scope, linked, n)
    log(f"distractors: fetching {len(chosen)} ULAN records")
    records = ulan.fetch_records(client, list(chosen), log=log)
    for record in records:
        owner = chosen.get(record.source_id, "")
        if owner:
            record.external_ids["wikidata"] = owner  # the real person, outside the evaluated scope
    save_jsonl(records, paths.distractors)
    log(f"distractors: {len(records)} records in {paths.distractors}")
    return len(records)
