"""Flag birth dates that do not add up, instead of trusting a single source.

Checks (each returns an English and an Italian message):

* the sources disagree (Wikidata vs ULAN birth or death year);
* the long text states another birth year: "(born 1962)", "(Avellino, 1962)", "nato nel 1962"...;
* the Italian Wikidata description carries another year, e.g. "pittore italiano (1962)";
* activity before the age of 12: Wikidata "work period (start)" (P2031), or a year in a
  sentence about exhibitions, films, studies or prizes that precedes birth + 12;
* a birth year so recent that the artist would be younger than 14.
"""

from __future__ import annotations

import re

from .merge import ArtistProfile
from .wikitext import ArtistText

Warning = tuple[str, str]  # (English, Italian)

_YEAR = r"(1[89]\d\d|20[0-3]\d)"
_BIRTH_PATTERNS = (
    rf"\(born[^)]{{0,40}}?\b{_YEAR}\b",
    rf"\bborn\b[^.;]{{0,60}}?\b{_YEAR}\b",
    rf"\bnat[oa]\b[^.;]{{0,60}}?\b{_YEAR}\b",
    rf"^[^(.]{{0,120}}\((?:[^()]*?[,;]\s*)?(?:\d{{1,2}}\s+\w+\s+)?{_YEAR}\s*(?:[\u2013-]|\))",
)
_ACTIVITY = re.compile(
    r"exhib|expos|espo|mostra|film|debut|esord|award|prize|premi|studi|graduat|diplom|found|fond|publish|pubblic|"
    r"cortometr|realizz|career|carriera|works? |lavor",
    re.IGNORECASE,
)
MIN_ACTIVE_AGE = 12


def stated_birth_years(text: str) -> set[int]:
    head = text[:600]
    years: set[int] = set()
    for pattern in _BIRTH_PATTERNS:
        for match in re.finditer(pattern, head, flags=re.IGNORECASE | re.MULTILINE):
            years.add(int(match.group(1)))
    return years


def early_activity_year(text: str, birth_year: int) -> tuple[int, str] | None:
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if not _ACTIVITY.search(sentence):
            continue
        for match in re.finditer(rf"\b{_YEAR}\b", sentence):
            year = int(match.group(1))
            if year < birth_year + MIN_ACTIVE_AGE and year != birth_year:
                return year, " ".join(sentence.split())[:160]
    return None


def check_dates(artist: ArtistProfile, text: ArtistText | None, *, current_year: int) -> list[Warning]:
    out: list[Warning] = []
    for conflict in artist.conflicts:
        field, _, values = conflict.partition(": ")
        what_en = "birth year" if field == "birth_year" else "death year"
        what_it = "anno di nascita" if field == "birth_year" else "anno di morte"
        out.append(
            (f"sources disagree on the {what_en}: {values}", f"le fonti non concordano sull'{what_it}: {values}")
        )
    birth = artist.birth_year
    if birth is None:
        return out
    if text is not None:
        for source, body in ((text.source, text.text), ("Wikidata (it)", text.description_it)):
            others = sorted(y for y in stated_birth_years(body) if abs(y - birth) > 1)
            if others:
                out.append(
                    (
                        f"{source} gives birth year {others[0]}, the record says {birth}",
                        f"{source} indica come anno di nascita il {others[0]}, la scheda dice {birth}",
                    )
                )
        if text.work_start is not None and text.work_start < birth + MIN_ACTIVE_AGE:
            out.append(
                (
                    f"active since {text.work_start} (Wikidata P2031) but born {birth}",
                    f"attiva/o dal {text.work_start} (Wikidata P2031) ma nata/o nel {birth}",
                )
            )
        early = early_activity_year(text.text, birth)
        if early is not None:
            year, sentence = early
            out.append(
                (
                    f"the text cites activity in {year}, before age {MIN_ACTIVE_AGE} if born {birth}: “{sentence}”",
                    f"il testo cita attività nel {year}, prima dei {MIN_ACTIVE_AGE} anni "
                    f"se nata/o nel {birth}: «{sentence}»",
                )
            )
    if birth > current_year - 14:
        out.append(
            (
                f"born {birth}: younger than 14, probably a wrong date",
                f"nata/o nel {birth}: meno di 14 anni, data probabilmente errata",
            )
        )
    return out
