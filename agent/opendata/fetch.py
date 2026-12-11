"""Download step: Wikidata artists, then a sample of their Getty ULAN records."""

from __future__ import annotations

from collections.abc import Callable

from . import ulan, wikidata
from .http import PoliteClient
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
