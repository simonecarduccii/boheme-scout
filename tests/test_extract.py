"""Card extraction, merging, goal parsing and the judge (no browser needed)."""

from __future__ import annotations

from agent.cards import ArtistCard, CardBook
from agent.extract import HeuristicExtractor
from agent.judge import Judge
from agent.llm import OllamaClient
from agent.observe import Link, Observation
from agent.query import ScoutQuery, find_area


def ig_profile() -> Observation:
    return Observation(
        url="https://ig.example/ada.rossi.photo/",
        title="Ada Rossi (@ada.rossi.photo) • Instagram photos and videos",
        meta={
            "og:type": "profile",
            "og:title": "Ada Rossi (@ada.rossi.photo) • Instagram photos and videos",
            "og:description": "1,240 Followers - See Instagram photos and videos from Ada Rossi",
        },
        text="Ada Rossi\n@ada.rossi.photo\nPhotographer · Turin\nurban memory & public space\n"
        "✉ ada.rossi@example.org\nFollowing\n@luca.bianchi.archive\n@giulia.conti.studio\nPosts\n"
        "Night Walks, a series made with @luca.bianchi.archive.",
        links=[Link(0, "Portfolio", "https://web.example/artists/ada-rossi.html")],
    )


def test_instagram_profile_card():
    [card] = HeuristicExtractor().extract(ig_profile())
    assert card.name == "Ada Rossi"
    assert card.handles == ["@ada.rossi.photo"]
    assert card.medium == ["photography"]  # not "video" from the og boilerplate
    assert card.themes == ["urban memory", "public space"]  # not "archives" from a handle
    assert card.area == "Turin"
    assert card.public_contacts == ["ada.rossi@example.org"]
    assert card.follows == ["@luca.bianchi.archive", "@giulia.conti.studio"]
    assert card.collaborations == ["@luca.bianchi.archive"]
    assert "https://web.example/artists/ada-rossi.html" in card.links


def test_json_ld_person_and_exhibition():
    person = {
        "@type": "Person",
        "name": "Giulia Conti",
        "jobTitle": "Painter",
        "knowsAbout": ["identity"],
        "homeLocation": {"name": "Milano"},
        "email": "mailto:giulia@example.org",
        "colleague": [{"name": "Sara Fontana"}],
    }
    [card] = HeuristicExtractor().extract(Observation(url="https://w.example/g", json_ld=[person]))
    assert (card.medium, card.area, card.themes) == (["painting"], "Milan", ["identity"])
    assert card.public_contacts == ["giulia@example.org"] and card.collaborations == ["Sara Fontana"]

    event = {
        "@type": "ExhibitionEvent",
        "name": "Materia",
        "performer": [
            {"@type": "Person", "name": "Giulia Conti", "jobTitle": "Painter"},
            {"@type": "Person", "name": "Sara Fontana", "jobTitle": "Sculptor"},
            {"@type": "Person", "name": "Ugo Neri", "jobTitle": "Painter"},
        ],
        "workFeatured": [{"@type": "CreativeWork", "creator": [{"name": "Giulia Conti"}, {"name": "Sara Fontana"}]}],
    }
    cards = {c.name: c for c in HeuristicExtractor().extract(Observation(url="https://w.example/e", json_ld=[event]))}
    assert set(cards) == {"Giulia Conti", "Sara Fontana", "Ugo Neri"}
    assert cards["Giulia Conti"].collaborations == ["Sara Fontana"]
    assert cards["Ugo Neri"].collaborations == []  # exhibiting together is not collaborating
    assert cards["Sara Fontana"].area == ""  # the venue's city is not the artist's


def test_non_artist_pages_yield_nothing():
    page = Observation(
        url="https://w.example/", title="Spazio Porta", text="Photography in Turin", meta={"og:type": "website"}
    )
    assert HeuristicExtractor().extract(page) == []


def test_cardbook_merges_and_resolves_handles():
    book = CardBook()
    book.add(HeuristicExtractor().extract(ig_profile()))
    book.add(
        [
            ArtistCard(
                name="Luca  Bianchi",
                medium=["photography"],
                area="Turin",
                links=["https://ig.example/luca.bianchi.archive/"],
            )
        ]
    )
    book.add([ArtistCard(name="ada rossi", themes=["archives"], links=["https://web.example/ada"])])
    ada = next(c for c in book.all() if c.name == "Ada Rossi")
    assert len(book) == 2
    assert ada.collaborations == ["Luca  Bianchi"]
    assert ada.follows == ["Luca  Bianchi", "@giulia.conti.studio"]
    assert ada.themes[-1] == "archives" and "https://web.example/ada" in ada.links


def test_query_parsing_and_scoring():
    query = ScoutQuery.parse("three emerging photographers in Torino working on public space")
    assert query.min_matches == 3
    assert query.mediums == {"photography"} and query.areas == {"Turin"} and query.themes == {"public space"}
    assert ScoutQuery.parse("2 painters").min_matches == 2
    assert ScoutQuery.parse("painters in Milan").min_matches == 3

    good = ArtistCard(name="A", medium=["photography"], area="Turin", themes=["public space"])
    wrong_city = ArtistCard(name="B", medium=["photography"], area="Milan", themes=["public space"])
    wrong_theme = ArtistCard(name="C", medium=["photography"], area="Turin", themes=["ecology"])
    assert query.score(good).is_match and query.score(good).value == 1.0
    assert not query.score(wrong_city).is_match
    assert not query.score(wrong_theme).is_match


def test_area_prefers_based_in_over_first_mention():
    assert find_area("Recent shows in Turin. Photographer based in Milan.") == "Milan"
    assert find_area("Works with archives of Turin factories. Bologna-based since 2019.") == "Bologna"
    assert find_area("A Milan-based painter, born in Rome.") == "Milan"
    assert find_area("Shows in Rome and Naples.") == "Rome"  # no explicit base: first city mentioned
    assert find_area("No city here.") == ""


def test_judge_explicit_criteria_and_llm_veto():
    query = ScoutQuery.parse("one painter in Milan")
    card = ArtistCard(name="Giulia Conti", medium=["painting"], area="Milan")
    assert not Judge().evaluate(query, []).satisfied
    assert Judge().evaluate(query, [card]).satisfied

    veto = OllamaClient(transport=lambda url, body: {"response": '{"satisfied": false, "reason": "not emerging"}'})
    verdict = Judge(veto).evaluate(query, [card])
    assert not verdict.satisfied and verdict.reason == "not emerging"


def test_own_page_area_beats_a_listing_mention():
    listing = ArtistCard(name="Noemi Sala", medium=["textile"], area="Turin")  # "Turin/Bologna" in a directory
    profile = Observation(
        url="https://w.example/noemi",
        title="Noemi Sala - textile",
        meta={"og:type": "profile"},
        text="Textile artist working with Turin factory archives.\nBologna-based since 2019.",
    )
    book = CardBook()
    book.add([listing])
    book.add(HeuristicExtractor().extract(profile))
    book.add([ArtistCard(name="Noemi Sala", area="Rome")])  # a later non-primary mention does not override
    [card] = book.all()
    assert card.area == "Bologna" and card.primary
    assert "primary" not in card.to_record()
