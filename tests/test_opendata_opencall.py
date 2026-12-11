"""Open-call brief parsing and the daily opencall command (fictional data)."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import jsonschema
import pytest

from agent.opendata.brief import parse_brief, read_brief
from agent.opendata.cli import main
from agent.opendata.merge import ArtistProfile
from agent.opendata.opencall import eligible, render_markdown, run_opencall, slugify
from agent.opendata.paths import DataPaths
from agent.opendata.records import ArtistRecord, Relation, save_jsonl
from agent.opendata.review import SCHEMA_PATH, validate_queue
from agent.opendata.wikitext import ArtistText

EXAMPLE = Path(__file__).resolve().parents[1] / "briefs" / "example_open_call.md"
TODAY = date(2026, 12, 11)


def artist(qid: str, name: str, **kw: object) -> ArtistProfile:
    return ArtistProfile(f"wikidata:{qid}", name, [ArtistRecord("wikidata", qid, name, **kw)])  # type: ignore[arg-type]


def test_example_brief_is_read_field_by_field() -> None:
    profile, summary = parse_brief(EXAMPLE.read_text(), today=TODAY)
    assert summary.title == "Soglie: abitare il margine"
    assert summary.disciplines == ["photography", "video and moving image", "installation"]
    assert summary.area == ["Italy"] and summary.born_from == 1991 and summary.career == "up to 35 years old"
    assert summary.theme_keywords[0] == "landscape" and "periferia" in summary.theme_keywords
    assert profile.weights["theme"] > 0 and profile.name.startswith("Open call: Soglie")
    assert "text" not in summary.to_dict()


@pytest.mark.parametrize(
    ("text", "disciplines", "area", "born_from", "born_to", "career"),
    [
        (
            "Call for painters and sculptors, international, under 30",
            ["painting", "sculpture"],
            [],
            1996,
            None,
            "up to 30 years old",
        ),
        (
            "Residenza a Torino per artisti emergenti: arte sonora",
            ["sound"],
            ["Torino", "Italy"],
            1986,
            None,
            "emerging (assumed: under 40)",
        ),
        ("European mid-career textile artists", ["textile"], ["Europe"], 1966, 1991, "mid-career"),
        (
            "Fumetto e illustrazione, nati dopo il 1995, Sicilia",
            ["drawing and illustration", "comics"],
            ["Sicilia", "Italy"],
            1995,
            None,
            "born from 1995",
        ),
        ("Fotografia; nate e nati dopo il 22 aprile 1991", ["photography"], [], 1991, None, "born from 1991"),
        ("Open to anyone, any medium. Max 10 images.", [], [], None, None, ""),
        ("Artiste italiane ed europee, età massima 40 anni", [], ["Italy", "Europe"], 1986, None, "up to 40 years old"),
    ],
)
def test_brief_variants(
    text: str, disciplines: list[str], area: list[str], born_from: int | None, born_to: int | None, career: str
) -> None:
    _, summary = parse_brief(text, today=TODAY)
    assert summary.disciplines == disciplines
    assert [a for a in summary.area if "international" not in a] == area
    assert (summary.born_from, summary.born_to, summary.career) == (born_from, born_to, career)


def test_international_brief_has_no_place_criterion() -> None:
    profile, summary = parse_brief("International open call for photographers", today=TODAY)
    assert profile.places == [] and profile.weights["place"] == 0 and summary.area[0].startswith("international")


def test_read_brief_accepts_file_or_text(tmp_path: Path) -> None:
    path = tmp_path / "b.md"
    path.write_text("Tema: acqua")
    assert read_brief(str(path)) == "Tema: acqua"
    assert read_brief("Tema: fuoco") == "Tema: fuoco"


def test_run_opencall_ranks_and_writes_json_and_markdown(tmp_path: Path) -> None:
    artists = [
        artist("Q1", "Ada Fit", birth_year=1995, countries=["Italy"], occupations=["photographer"],
               description="photographer of urban periphery", website="https://ada.example"),
        artist("Q2", "Bea Text", birth_year=1992, countries=["Italy"], occupations=["video artist"],
               relations=[Relation("represented_by", "wikidata:Q9", "Galleria")]),
        artist("Q5", "Cleo Plain", birth_year=1993, countries=["Italy"], occupations=["photographer"]),
        artist("Q3", "Old Photographer", birth_year=1950, countries=["Italy"], occupations=["photographer"]),
        artist("Q6", "Foreign Photographer", birth_year=1995, countries=["France"], occupations=["photographer"]),
        artist("Q4", "Dead Photographer", birth_year=1992, death_year=2020, countries=["Italy"],
               occupations=["photographer"]),
    ]  # fmt: skip
    long_text = ArtistText(
        "Bea Text (Roma, 1962) is an Italian video artist. Her films follow the changing borders of the city.",
        "Wikipedia (en)",
        "https://en.wikipedia.org/wiki/Bea_Text",
    )
    json_path, md_path, queue = run_opencall(
        EXAMPLE.read_text(), artists, tmp_path, today=TODAY, generated_at=datetime(2026, 12, 11, tzinfo=timezone.utc),
        texts=lambda arts: {"wikidata:Q2": long_text},
        similarity=lambda query, bodies: {"wikidata:Q2": (0.9, "Her films follow the changing borders of the city.")},
        similarity_label="test-embeddings",
    )  # fmt: skip
    assert json_path.parent.name == "2026-12-11-soglie-abitare-il-margine"
    names = [i["name"] for i in queue["items"]]
    # Bea scores highest, but her birth year is doubtful and the call has an age limit: she goes last
    assert names == ["Ada Fit", "Cleo Plain", "Bea Text"] and queue["items"][2]["score"] > queue["items"][0]["score"]
    assert not {"Old Photographer", "Foreign Photographer", "Dead Photographer"} & set(names)  # hard filters
    ada, cleo, bea = queue["items"]
    assert any(r.startswith("theme 'border'") for r in bea["reasons"])
    assert any("similarity 0.90" in r for r in bea["reasons"]) and any("affinità 0,90" in r for r in bea["reasons_it"])
    assert bea["warnings"] and "1962" in bea["warnings"][0] and bea["details"]["text_url"].endswith("Bea_Text")
    assert any(r.startswith("theme 'urban'") for r in ada["reasons"])
    assert cleo["reasons_it"][-1] == "tema non valutabile: nessun testo esteso sul lavoro"
    saved = json.loads(json_path.read_text())
    jsonschema.validate(saved, json.loads(SCHEMA_PATH.read_text()))
    assert validate_queue(saved) == [] and saved["brief"]["born_from"] == 1991
    md = md_path.read_text()
    assert md.startswith("# Coda di revisione: Soglie") and "## Come è stato letto il bando" in md
    assert "### 3. Bea Text — 0," in md and "⚠ date da verificare" in md and "**Da verificare:**" in md
    assert "in fondo alla coda" in md
    assert "[wikidata Q1](https://www.wikidata.org/wiki/Q1)" in md and "[Wikipedia (en)](https://en.wikipedia.org" in md
    assert "Sito: https://ada.example" in md and "test-embeddings" in md and "nate/i dal 1991 in poi" in md
    assert "fotografia, video e immagine in movimento, installazione" in md and "fino a 35 anni" in md


def test_markdown_edge_cases() -> None:
    _, summary = parse_brief("International call. Mid-career artists.", today=TODAY)
    queue = {"generated_at": "t", "items": []}
    out = render_markdown(queue, summary)
    assert "Nessuna candidatura" in out and "metà carriera" in out and "internazionale" in out
    assert "nate/i tra il 1966 e il 1991" in out
    summary.born_from, summary.career = None, ""
    item = {
        "name": "X",
        "score": 0.5,
        "reasons": ["r"],
        "sources": [],
        "details": {"conflicts": ["birth_year: 1 vs 2"]},
    }
    out = render_markdown({"generated_at": "t", "items": [item]}, summary)
    assert "nate/i entro il 1991" in out and "Le fonti non concordano" in out and "non specificata" in out
    summary.born_to = None
    summary.career = "born from 1990"
    assert "nate/i dal 1990" in render_markdown(queue, summary) and "nessun limite" in render_markdown(queue, summary)
    summary.career = "emerging (assumed: under 40)"
    assert "emergenti" in render_markdown(queue, summary)
    assert slugify("!!!") == "open-call" and slugify("Soglie: abitare") == "soglie-abitare"


def test_cli_opencall(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from opendata_fixtures import synthetic_dataset

    paths = DataPaths(tmp_path / "data")
    wikidata, ulan = synthetic_dataset(40)
    for record in wikidata[:10]:
        record.birth_year = 1995
    save_jsonl(wikidata, paths.wikidata)
    save_jsonl(ulan, paths.ulan)
    base = ["--data-dir", str(paths.root)]
    assert main([*base, "eval-match", "--bootstrap", "5", "--out", str(tmp_path / "m.json")]) == 0
    brief = ["opencall", "--brief", "Fotografia, Italia, under 35", "--limit", "5"]
    assert main([*base, *brief, "--no-text", "--no-embeddings"]) == 0
    out = capsys.readouterr().out
    assert "disciplines=['photography']" in out and "nothing was sent anywhere" in out
    assert list((paths.out / "opencall").glob("*/review_queue.md"))


def test_age_limit_is_strict_on_known_birth_years() -> None:
    profile, _ = parse_brief("Fotografia; nate e nati dopo il 22 aprile 1991", today=TODAY)
    components = {"media": 1.0, "place": 0.0, "generation": 0.6, "network": 0.0, "theme": 0.0}
    assert eligible(profile, components, 1991) and eligible(profile, components, 2001)
    assert not eligible(profile, components, 1990)  # the soft margin is for ranking, not for eligibility
    assert eligible(profile, components, None)
