"""Error paths: malformed pages, unreachable start URLs, scroll/read actions, bench helpers."""

from __future__ import annotations

import json
from typing import Any

import pytest

from agent.config import ScoutConfig
from agent.loop import Scout
from agent.observe import Link, Observation, _parse_json_ld
from agent.pacing import CrawlGuard
from agent.policy import HeuristicPolicy, ScriptedPolicy, _target_url
from bench.runner import load_tasks, score_task


def test_json_ld_parsing_ignores_garbage():
    blocks = [
        '"just a string"',
        "42",
        "{not json",
        json.dumps([{"@type": "Person"}, 3]),
        json.dumps({"@graph": [{"@type": "Event"}]}),
        json.dumps({"@type": "Person", "name": "A"}),
    ]
    assert [item["@type"] for item in _parse_json_ld(blocks)] == ["Person", "Event", "Person"]


def test_target_url_of_raw_actions():
    page = Observation(url="https://w.example/", links=[Link(0, "A", "https://w.example/a")])
    assert _target_url({"action": "navigate", "url": "https://x.example/"}, page) == "https://x.example/"
    assert _target_url({"action": "click", "link_id": "0"}, page) == "https://w.example/a"
    assert _target_url({"action": "click_link"}, page) is None
    assert _target_url({"action": "click_link", "link_id": 5}, page) is None
    assert _target_url({"action": "scroll"}, page) is None


def test_unreachable_start_url_is_reported(browser: Any, config: ScoutConfig):
    from agent.browser import new_read_only_page

    context, page, _ = new_read_only_page(browser, config)
    try:
        guard = CrawlGuard(config, robots_fetcher=lambda url: "")
        result = Scout(page, HeuristicPolicy(), guard, config=config).run("one painter", "http://127.0.0.1:9/")
    finally:
        context.close()
    assert not result.success and result.stop_reason.startswith("start URL failed to load")


def test_scroll_and_read_are_in_page_actions(sites, run_scout):
    result = run_scout(ScriptedPolicy([{"action": "scroll"}, {"action": "read"}]), "one painter", sites.web + "/")
    assert [t["status"] for t in result.trace] == ["ok", "ok", "ok"]
    assert all(t["target"] is None for t in result.trace)


def test_bench_helpers(tmp_path):
    assert score_task(["Ada Rossi", "Noemi Sala"], ["ada rossi", "Luca Bianchi"]) == (1, 2, 2)
    assert len(load_tasks()) == 5
    bad = tmp_path / "tasks.json"
    bad.write_text(json.dumps([{"goal": "x", "start": "ftp:/", "expected": []}]))
    with pytest.raises(ValueError, match="start must look like"):
        load_tasks(bad)
    bad.write_text(json.dumps([{"goal": "x"}]))
    with pytest.raises(ValueError, match="missing"):
        load_tasks(bad)
    bad.write_text("[]")
    with pytest.raises(ValueError, match="non-empty"):
        load_tasks(bad)
