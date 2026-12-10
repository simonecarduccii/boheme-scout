"""End-to-end runs of the observe -> act loop on the local fixture sites."""

from __future__ import annotations

import csv
import json
from dataclasses import replace

from agent.export.formats import save_run
from agent.policy import HeuristicPolicy, ScriptedPolicy


class ClickByTextPolicy:
    """Fake LLM: clicks links by visible text, in order, then says done."""

    def __init__(self, texts: list[str]) -> None:
        self.texts = iter(texts)

    def choose(self, query, observation, history):
        text = next(self.texts, None)
        if text is None:
            return {"action": "done", "reason": "nothing left"}
        link = next(lk for lk in observation.links if lk.text.startswith(text))
        return {"action": "click_link", "link_id": link.id, "reason": f"open {text}"}


def test_multi_step_goal_succeeds(sites, run_scout):
    policy = ClickByTextPolicy(["Artists", "Ada Rossi", "Artists", "Luca Bianchi"])
    result = run_scout(policy, "two photographers in Turin working on public space", sites.web + "/")

    assert result.success, result.stop_reason
    assert result.steps == 4
    assert [t["status"] for t in result.trace] == ["ok"] * 4
    assert [c.name for c in result.cards] == ["Ada Rossi", "Luca Bianchi"]
    ada = result.cards[0]
    assert ada.area == "Turin" and "photography" in ada.medium
    assert "ada.rossi@example.org" in ada.public_contacts
    assert "based in Turin" in ada.match_reason and ada.score == 1.0


def test_impossible_goal_stops_at_step_limit(sites, run_scout, config):
    cfg = replace(config, max_steps=5)
    result = run_scout(HeuristicPolicy(), "three sculptors in Palermo", sites.web + "/", cfg)

    assert not result.success
    assert result.steps == 5
    assert result.stop_reason.startswith("step limit (5) reached")
    assert result.cards == []


def test_invalid_actions_are_recorded_and_the_run_continues(sites, run_scout):
    policy = ScriptedPolicy(
        [
            {"action": "fly"},
            "not even an object",
            {"action": "click_link"},
            {"action": "click_link", "link_id": 999},
            {"action": "navigate", "url": "javascript:alert(1)"},
            {"action": "navigate", "url": sites.web + "/artists/ada-rossi.html"},
            {"action": "navigate", "url": sites.web + "/artists/luca-bianchi.html"},
        ]
    )
    result = run_scout(policy, "two photographers in Turin", sites.web + "/")

    assert [t["status"] for t in result.trace] == ["invalid"] * 5 + ["ok", "ok"]
    assert "no link with id 999" in result.trace[3]["detail"]
    assert result.success


def test_policy_done_ends_the_run(sites, run_scout):
    result = run_scout(ScriptedPolicy([]), "three photographers in Turin", sites.web + "/")
    assert not result.success
    assert result.steps == 1
    assert result.stop_reason.startswith("policy stopped")


def test_heuristic_policy_finds_artists_and_relations(sites, run_scout, config):
    cfg = replace(config, max_steps=12)
    result = run_scout(HeuristicPolicy(), "one illustrator in Bologna", sites.ig + "/ada.rossi.photo/", cfg)

    assert result.success, result.stop_reason
    assert [c.name for c in result.cards] == ["Paolo Ferri"]
    edges = {(e["source"], e["target"], e["type"]) for e in result.graph["edges"]}
    assert ("Ada Rossi", "Luca Bianchi", "collaboration") in edges
    assert ("Giulia Conti", "Paolo Ferri", "follows") in edges


def test_run_folder_contains_trace_and_exports(sites, run_scout, tmp_path):
    policy = ClickByTextPolicy(["Artists", "Ada Rossi", "Artists", "Luca Bianchi"])
    result = run_scout(policy, "two photographers in Turin", sites.web + "/")
    folder = save_run(result, tmp_path)

    trace = json.loads((folder / "trace.json").read_text())
    assert trace["success"] and len(trace["trace"]) == 4
    assert {"step", "url", "action", "status", "target", "matches"} <= set(trace["trace"][0])
    rows = list(csv.DictReader((folder / "artists.csv").open(encoding="utf-8")))
    assert [r["name"] for r in rows] == ["Ada Rossi", "Luca Bianchi"]
    graph = json.loads((folder / "graph.json").read_text())
    assert graph["edges"] == [{"source": "Ada Rossi", "target": "Luca Bianchi", "type": "collaboration"}]
    notion = json.loads((folder / "notion_rows.json").read_text())
    assert notion[0]["properties"]["Name"]["title"][0]["text"]["content"] == "Ada Rossi"
