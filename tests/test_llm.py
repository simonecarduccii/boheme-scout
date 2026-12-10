"""Ollama-backed components with a fake transport: no network, no model."""

from __future__ import annotations

import json

import pytest

from agent.extract import OllamaExtractor
from agent.llm import LLMError, OllamaClient
from agent.observe import Link, Observation
from agent.policy import OllamaPolicy
from agent.query import ScoutQuery


def fake_client(reply: str, calls: list | None = None) -> OllamaClient:
    def transport(url, body):
        if calls is not None:
            calls.append((url, body))
        return {"response": reply}

    return OllamaClient(model="test-model", transport=transport)


OBS = Observation(
    url="https://w.example/artists/",
    title="Artists",
    text="Artists",
    links=[Link(0, "Ada Rossi", "https://w.example/artists/ada")],
)


def test_client_sends_json_request_and_parses_reply():
    calls: list = []
    client = fake_client('{"ok": true}', calls)
    assert client.generate_json("hi") == {"ok": True}
    url, body = calls[0]
    assert url == "http://localhost:11434/api/generate"
    assert body["format"] == "json" and body["model"] == "test-model" and body["stream"] is False
    assert body["think"] is False


@pytest.mark.parametrize("reply", ["not json", "[1, 2]"])
def test_client_rejects_non_object_replies(reply):
    with pytest.raises(LLMError):
        fake_client(reply).generate_json("hi")


def test_policy_prompt_and_action():
    calls: list = []
    policy = OllamaPolicy(fake_client('{"action": "click_link", "link_id": 0}', calls))
    action = policy.choose(ScoutQuery.parse("two photographers in Turin"), OBS, [])
    assert action == {"action": "click_link", "link_id": 0}
    prompt = calls[0][1]["prompt"]
    assert "READ-ONLY" in prompt and "[0] Ada Rossi" in prompt and "photography" in prompt


def test_policy_turns_garbage_into_an_invalid_action():
    action = OllamaPolicy(fake_client("I think you should click")).choose(ScoutQuery.parse("x"), OBS, [])
    assert action["action"] == "invalid"


def test_extractor_canonicalizes_llm_output():
    reply = json.dumps(
        {
            "artists": [
                {
                    "name": "Ada Rossi",
                    "medium": ["Photographer"],
                    "area": "Torino, IT",
                    "themes": ["Urban memory"],
                    "public_contacts": "ada@example.org",
                },
                {"name": ""},
                "garbage",
            ]
        }
    )
    [card] = OllamaExtractor(fake_client(reply)).extract(OBS)
    assert card.medium == ["photography"] and card.area == "Turin" and card.themes == ["urban memory"]
    assert card.public_contacts == ["ada@example.org"]
    assert card.links[0] == OBS.url


def test_extractor_survives_model_errors():
    assert OllamaExtractor(fake_client("nope")).extract(OBS) == []


def test_policy_flags_visited_pages():
    calls: list = []
    policy = OllamaPolicy(fake_client('{"action": "done"}', calls))
    here = Observation(url="https://w.example/artists/ada", links=[Link(0, "Artists", "https://w.example/artists/")])
    policy.choose(ScoutQuery.parse("x"), OBS, [])
    policy.choose(ScoutQuery.parse("x"), here, [])
    assert "[0] Artists -> https://w.example/artists/ (ALREADY VISITED)" in calls[-1][1]["prompt"]


def test_policy_falls_back_to_frontier_when_model_gives_up():
    page = Observation(
        url="https://w.example/",
        links=[
            Link(0, "Open call", "https://w.example/open-call"),
            Link(1, "Ada Rossi portfolio", "https://w.example/artists/ada"),
        ],
    )
    policy = OllamaPolicy(fake_client('{"action": "done", "reason": "all visited"}'))
    action = policy.choose(ScoutQuery.parse("photographers in Turin"), page, [])
    assert action["action"] == "click_link" and action["link_id"] == 1
    assert action["reason"].startswith("fallback") and policy.overrides == 1


def test_policy_keeps_model_choice_and_allows_done_when_nothing_is_left():
    page = Observation(url="https://w.example/", links=[Link(0, "Ada Rossi", "https://w.example/artists/ada")])
    policy = OllamaPolicy(fake_client('{"action": "click_link", "link_id": 0}'))
    assert policy.choose(ScoutQuery.parse("x"), page, []) == {"action": "click_link", "link_id": 0}
    done = OllamaPolicy(fake_client('{"action": "done"}'))
    assert done.choose(ScoutQuery.parse("x"), Observation(url="https://w.example/"), []) == {"action": "done"}


def test_policy_breaks_scroll_loops_with_the_frontier():
    page = Observation(url="https://w.example/marta", links=[Link(0, "Luca Bianchi", "https://w.example/artists/luca")])
    policy = OllamaPolicy(fake_client('{"action": "scroll", "reason": "look for more"}'))
    query = ScoutQuery.parse("photographers in Turin")
    assert policy.choose(query, page, [])["action"] == "scroll"  # one scroll per page is fine
    second = policy.choose(query, page, [])
    assert second["action"] == "click_link" and second["reason"].startswith("fallback")
    assert policy.overrides == 1
    # with nothing left to open, the model's scroll stands
    assert policy.choose(query, page, [])["action"] == "scroll"
