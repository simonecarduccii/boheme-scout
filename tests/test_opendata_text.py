"""Wikipedia leads, embeddings (fake Ollama), date checks and the theme component."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent.opendata import cli
from agent.opendata.affinity import EditorialProfile, Facet, ThemeEvidence, keyword_at, score_affinity
from agent.opendata.datecheck import check_dates, early_activity_year, stated_birth_years
from agent.opendata.embeddings import EmbeddingError, OllamaEmbedder, brief_similarities, cosine, sentences
from agent.opendata.http import Response, RobotsDisallowed
from agent.opendata.merge import ArtistProfile
from agent.opendata.records import ArtistRecord, save_jsonl
from agent.opendata.wikitext import ArtistText, article_title, collect_texts, fetch_article_info, lead_text

HTML = """<html><body><div class="mw-parser-output">
<table><tr><td><p>Infobox paragraph that should be skipped entirely</p></td></tr></table>
<p>Ada Rossi (Torino, 1984) is an Italian photographer.<sup>[1]</sup> Her work explores urban peripheries.</p>
<p>short</p>
<style>.x{}</style>
<p>In 2010 she exhibited at a fictional gallery in Milan and won a prize.[2]</p>
</div></body></html>"""


def test_lead_text_keeps_paragraphs_and_drops_noise() -> None:
    text = lead_text(HTML)
    assert text.startswith("Ada Rossi (Torino, 1984) is an Italian photographer. Her work")
    assert "Infobox" not in text and "[1]" not in text and "[2]" not in text and "short" not in text
    assert article_title("https://it.wikipedia.org/wiki/Ada_Rossi_%28artista%29") == "Ada Rossi (artista)"


class FakeClient:
    def __init__(self, *, sparql_fails: bool = False) -> None:
        self.sparql_fails = sparql_fails
        self.got: list[str] = []

    def post_form(self, url: str, form: dict[str, str], *, accept: str = "") -> Response:
        if self.sparql_fails:
            raise RobotsDisallowed("offline")
        rows = [
            {
                "item": {"value": "http://www.wikidata.org/entity/Q1"},
                "enArticle": {"value": "https://en.wikipedia.org/wiki/Ada_Rossi"},
                "itDesc": {"value": "fotografa italiana (1984)"},
                "workStart": {"value": "2005-01-01T00:00:00Z"},
            },
            {
                "item": {"value": "http://www.wikidata.org/entity/Q1"},
                "itArticle": {"value": "https://it.wikipedia.org/wiki/Ada_Rossi"},
                "workStart": {"value": "1999"},
            },
            {
                "item": {"value": "http://www.wikidata.org/entity/Q2"},
                "enArticle": {"value": "https://en.wikipedia.org/wiki/Missing"},
            },
            {
                "item": {"value": "http://www.wikidata.org/entity/Q3"},
                "enArticle": {"value": "https://en.wikipedia.org/wiki/Blocked"},
            },
        ]
        assert "wd:Q1" in form["query"]
        return Response(200, json.dumps({"results": {"bindings": rows}}).encode(), {})

    def get(self, url: str, *, accept: str = "") -> Response:
        self.got.append(url)
        if url.endswith("Blocked"):
            raise RobotsDisallowed(url)
        if url.endswith("Missing"):
            return Response(404, b"", {})
        return Response(200, HTML.encode(), {})


def test_fetch_article_info_merges_rows() -> None:
    infos = fetch_article_info(FakeClient(), ["Q1", "Q2", "not-a-qid"])  # type: ignore[arg-type]
    assert infos["Q1"].urls == {
        "en": "https://en.wikipedia.org/wiki/Ada_Rossi",
        "it": "https://it.wikipedia.org/wiki/Ada_Rossi",
    }
    assert infos["Q1"].work_start == 1999 and infos["Q1"].description_it == "fotografa italiana (1984)"
    assert fetch_article_info(FakeClient(), ["bad"]) == {}  # type: ignore[arg-type]


def test_collect_texts_prefers_wikipedia_and_falls_back() -> None:
    client = FakeClient()
    items = [("wikidata:Q1", "d1"), ("wikidata:Q2", "d2"), ("wikidata:Q3", "d3"), ("ulan:5", "bio")]
    texts = collect_texts(client, items)  # type: ignore[arg-type]
    assert texts["wikidata:Q1"].source == "Wikipedia (en)" and texts["wikidata:Q1"].url.endswith("Ada_Rossi")
    assert texts["wikidata:Q2"].text == "d2" and texts["wikidata:Q2"].source == "Wikidata"
    assert texts["wikidata:Q3"].text == "d3" and texts["ulan:5"].text == "bio"
    offline = collect_texts(FakeClient(sparql_fails=True), items)  # type: ignore[arg-type]
    assert offline["wikidata:Q1"].text == "d1"


class FakeOllama:
    """Bag-of-words vectors over a tiny vocabulary: deterministic 'embeddings'."""

    VOCAB = ("border", "periphery", "urban", "photographer", "italian", "portrait", "family", "landscape")

    def __init__(self, fail: bool = False, bad: bool = False) -> None:
        self.fail, self.bad = fail, bad
        self.inputs: list[str] = []

    def __call__(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self.fail:
            raise EmbeddingError("down")
        texts = payload["input"]
        self.inputs.extend(texts)
        if self.bad:
            return {"embeddings": []}
        return {"embeddings": [[float(w in t.lower()) + 0.01 for w in self.VOCAB] for t in texts]}


def test_embedder_caches_on_disk(tmp_path: Path) -> None:
    fake = FakeOllama()
    embedder = OllamaEmbedder(cache_dir=tmp_path, transport=fake, batch=2)
    first = embedder.embed(["a border", "urban", "a border", "landscape"])
    assert len(first) == 4 and embedder.calls == 2 and first[0] == first[2]
    again = OllamaEmbedder(cache_dir=tmp_path, transport=FakeOllama(fail=True))
    assert again.embed(["urban"]) == [first[1]]  # from disk, no call
    with pytest.raises(EmbeddingError):
        again.embed(["new text"])
    with pytest.raises(EmbeddingError, match="unexpected reply"):
        OllamaEmbedder(transport=FakeOllama(bad=True)).embed(["x"])
    assert cosine([1, 0], [0, 1]) == 0.0 and cosine([0, 0], [1, 1]) == 0.0


def test_brief_similarities_are_calibrated_against_generic_bios() -> None:
    embedder = OllamaEmbedder(transport=FakeOllama())
    texts = {
        "a": "Italian photographer. Her pictures follow the border of the urban periphery.",
        "b": "Italian photographer",
        "c": "",
    }
    sims = brief_similarities(embedder, "border, periphery, urban landscape", texts, anchors=("Italian photographer",))
    assert sims["a"].score > 0.5 and "border" in sims["a"].snippet
    assert sims["b"].score == 0.0 and "c" not in sims
    assert sentences("One sentence that is long enough. Short. Another one that is long enough!") == [
        "One sentence that is long enough.",
        "Another one that is long enough!",
    ]


def wd(name: str = "Ada", **kw: Any) -> ArtistProfile:
    return ArtistProfile("wikidata:Q1", name, [ArtistRecord("wikidata", "Q1", name, **kw)])


def test_date_checks() -> None:
    assert stated_birth_years("Bruno Vela (Avellino, 1962) is a painter.") == {1962}
    assert stated_birth_years("Ada (born 3 May 1984) is a photographer.") == {1984}
    assert stated_birth_years("Ada è nata a Torino nel 1984.") == {1984}
    assert early_activity_year("Since 2000, date of his debut short film, he exhibits.", 1992) == (
        2000,
        "Since 2000, date of his debut short film, he exhibits.",
    )
    assert early_activity_year("The museum opened in 1950.", 1990) is None
    text = ArtistText(
        "Ada (Torino, 1962) is a painter. In 1985 she had her first exhibition.",
        "Wikipedia (it)",
        description_it="pittrice italiana (1962)",
        work_start=1980,
    )
    both = wd(birth_year=1992)
    both.records.append(ArtistRecord("ulan", "5", "Ada", birth_year=1962))
    both.conflicts = ["birth_year: 1962 vs 1992"]
    warnings = check_dates(both, text, current_year=2026)
    joined = " | ".join(en for en, _ in warnings)
    assert "sources disagree on the birth year" in joined and "Wikipedia (it) gives birth year 1962" in joined
    assert "Wikidata (it) gives birth year 1962" in joined and "active since 1980 (Wikidata P2031)" in joined
    assert "activity in 1985" in joined
    assert all(it for _, it in warnings)
    assert check_dates(wd(birth_year=2020), None, current_year=2026)[0][1].startswith("nata/o nel 2020")
    assert check_dates(wd(), text, current_year=2026) == []
    death = wd()
    death.conflicts = ["death_year: 2001 vs 2003"]
    assert "anno di morte" in check_dates(death, None, current_year=2026)[0][1]


def test_theme_component_keywords_similarity_and_neutral() -> None:
    profile = EditorialProfile("p", weights={"theme": 1.0}, theme_keywords=("border",))
    assert keyword_at("crossing borders daily", "border") == 9 and keyword_at("borderline", "border") == -1
    via_text = score_affinity(
        profile, wd(), theme=ThemeEvidence(text="x. She films the border. y", source="Wikipedia (en)")
    )
    assert via_text.score == 0.6 and via_text.reasons[0] == "theme 'border' (Wikipedia (en)): “She films the border.”"
    long_text = "a " * 200 + "She films the border " + "b " * 200
    clipped = score_affinity(profile, wd(), theme=ThemeEvidence(text=long_text, source="Wikipedia (en)"))
    assert len(clipped.reasons[0]) < 260
    via_sim = score_affinity(profile, wd(), theme=ThemeEvidence(similarity=0.8, snippet="s", source="Wikipedia (en)"))
    assert via_sim.score == 0.8 and via_sim.reasons_it[0].startswith("testo vicino al tema del bando (affinità 0,80)")
    neutral = score_affinity(profile, wd(), theme=ThemeEvidence(text="Italian photographer", source="Wikidata"))
    assert neutral.score == 0.2 and neutral.reasons_it == ("tema non valutabile: nessun testo esteso sul lavoro",)
    short = score_affinity(profile, wd(description="photographer of borders"))
    assert short.score == 0.7
    dead = score_affinity(profile, wd(death_year=2000))
    assert dead.reasons_it == ("esclusa/o: morta/o nel 2000",)
    it_profile = EditorialProfile("p", media=[Facet("photography", ("photograph",), 1.0, "fotografia")], places=[
        Facet("Italy", ("italy",), 1.0, "Italia")], born_from=1990, network_keywords=("biennale",))  # fmt: skip
    from agent.opendata.records import Relation

    artist = wd(occupations=["photographer"], countries=["Italy"], birth_year=1988,
                relations=[Relation("exhibited_at", "wikidata:Q9", "Example Biennale")])  # fmt: skip
    reasons_it = score_affinity(it_profile, artist).reasons_it
    assert reasons_it[:3] == (
        "lavora con fotografia (ruolo: photographer)",
        "cittadinanza: Italy (Italia)",
        "nata/o nel 1988, 2 anni fuori dalla fascia d'età",
    )
    assert reasons_it[3] == "ha esposto a: Example Biennale"


def test_cli_opencall_with_text_and_embeddings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from opendata_fixtures import synthetic_dataset

    data = tmp_path / "data"
    wikidata, ulan = synthetic_dataset(40)
    for record in wikidata[:12]:
        record.birth_year = 1995
    save_jsonl(wikidata, data / "raw" / "wikidata_artists.jsonl")
    save_jsonl(ulan, data / "raw" / "ulan_records.jsonl")
    assert cli.main(["--data-dir", str(data), "eval-match", "--bootstrap", "5", "--out", str(tmp_path / "m.json")]) == 0
    monkeypatch.setattr(
        cli,
        "collect_texts",
        lambda client, items: {
            k: ArtistText(f"{d} who photographs the urban border.", "Wikipedia (en)") for k, d in items
        },
    )
    monkeypatch.setattr(cli, "OllamaEmbedder", lambda **kw: OllamaEmbedder(transport=FakeOllama()))
    args = ["--data-dir", str(data), "opencall", "--brief", "Tema: urban border\\nFotografia, Italia, under 35"]
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "nothing was sent anywhere" in out
    queue = json.loads(next((data / "out" / "opencall").glob("*/review_queue.json")).read_text())
    assert queue["semantic"].startswith("nomic-embed-text")
    monkeypatch.setattr(cli, "OllamaEmbedder", lambda **kw: OllamaEmbedder(transport=FakeOllama(fail=True)))
    assert cli.main(args) == 0
    assert "continuing with theme keywords only" in capsys.readouterr().out
