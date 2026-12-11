"""Synthetic, fictional open-data records for tests (no real people)."""

from __future__ import annotations

import random

from agent.opendata.records import ArtistRecord, Relation

GIVEN = ["Ada", "Luca", "Marta", "Paolo", "Giulia", "Noemi", "Sara", "Elena", "Davide", "Irene", "Tomas", "Lena"]
FAMILY = ["Rossi", "Bianchi", "Greco", "Ferri", "Conti", "Sala", "Fontana", "Marino", "Russo", "Vela", "Moro", "Neri"]
COUNTRIES = [("Italy", "Italian"), ("France", "French"), ("Germany", "German"), ("Japan", "Japanese")]
ROLES = [("photographer", "photographers"), ("painter", "painters (artists)"), ("video artist", "video artists")]


def synthetic_dataset(n_artists: int = 120, seed: int = 3) -> tuple[list[ArtistRecord], list[ArtistRecord]]:
    """Wikidata-like and ULAN-like records of the same fictional people, with homonyms and noise.

    Every ULAN record is linked from exactly one Wikidata record through ``external_ids['ulan']``
    (the gold). Extra Wikidata-only homonyms (same name, other birth year/country) act as traps
    for the exact-name baseline; some ULAN names are spelled differently.
    """
    rng = random.Random(seed)
    wikidata: list[ArtistRecord] = []
    ulan: list[ArtistRecord] = []
    for n in range(n_artists):
        given, family = GIVEN[n % len(GIVEN)], FAMILY[(n // len(GIVEN)) % len(FAMILY)]
        name = f"{given} {family}"
        year = 1960 + rng.randrange(40)
        country, demonym = COUNTRIES[rng.randrange(len(COUNTRIES))]
        role, ulan_role = ROLES[rng.randrange(len(ROLES))]
        ulan_id = str(500_000_000 + n)
        qid = f"Q{1000 + n}"
        wikidata.append(
            ArtistRecord(
                source="wikidata",
                source_id=qid,
                name=name,
                birth_year=year,
                countries=[country],
                nationalities=[demonym],
                occupations=[role],
                external_ids={"ulan": ulan_id},
                popularity=rng.randrange(30),
                relations=[Relation("represented_by", "wikidata:Q9", "Galleria Esempio")] if n % 7 == 0 else [],
            )
        )
        spelled = f"{family}, {given}" if n % 3 else f"{given[0]}. {family}"  # initials break exact-name matching
        ulan.append(
            ArtistRecord(
                source="ulan",
                source_id=ulan_id,
                name=spelled,
                aliases=[name] if n % 3 == 0 and n % 2 == 0 else [],
                birth_year=year if n % 5 else year + 1,
                nationalities=[demonym],
                occupations=[ulan_role],
            )
        )
        if n % 4 == 0:  # a homonym without ULAN record
            other_country, other_demonym = COUNTRIES[(COUNTRIES.index((country, demonym)) + 1) % len(COUNTRIES)]
            wikidata.append(
                ArtistRecord(
                    source="wikidata",
                    source_id=f"Q{5000 + n}",
                    name=name,
                    birth_year=year + 15,
                    countries=[other_country],
                    nationalities=[other_demonym],
                    occupations=["sculptor"],
                )
            )
    return wikidata, ulan
