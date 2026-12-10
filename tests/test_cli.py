"""Command line entry point, with the browser and Ollama replaced by fakes."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from agent import cli
from agent.config import ScoutConfig
from agent.extract import HeuristicExtractor, HybridExtractor, OllamaExtractor
from agent.policy import HeuristicPolicy, OllamaPolicy


@pytest.fixture
def fake_session(monkeypatch: pytest.MonkeyPatch, browser: Any) -> list[ScoutConfig]:
    """Replace the Chromium launch with a page from the shared test browser."""
    from agent.browser import new_read_only_page

    used: list[ScoutConfig] = []

    @contextmanager
    def session(config: ScoutConfig, headless: bool = True) -> Iterator[tuple[Any, list[str]]]:
        used.append(config)
        context, page, blocked = new_read_only_page(browser, config)
        try:
            yield page, blocked
        finally:
            context.close()

    monkeypatch.setattr(cli, "read_only_session", session)
    return used


def test_offline_run_reaches_the_goal_and_saves_exports(sites, fake_session, tmp_path, capsys):
    code = cli.main(
        [
            "one illustrator in Bologna",
            "--url",
            sites.ig + "/ada.rossi.photo/",
            "--offline",
            "--allow-instagram",
            "--instagram-host",
            sites.ig_netloc,
            "--delay",
            "0",
            "0",
            "--out",
            str(tmp_path),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert " 1. Paolo Ferri" in out
    summary = json.loads(out[: out.index("\n}") + 2])
    assert summary["success"] is True
    [folder] = list(tmp_path.iterdir())
    assert (folder / "artists.json").exists() and (folder / "trace.json").exists()
    assert fake_session[0].delay_range == (0.0, 0.0) and sites.ig_netloc in fake_session[0].instagram_hosts


def test_unreached_goal_exits_with_1(sites, fake_session, tmp_path):
    code = cli.main(
        [
            "three sculptors in Palermo",
            "--url",
            sites.web + "/",
            "--offline",
            "--max-steps",
            "1",
            "--delay",
            "0",
            "0",
            "--out",
            str(tmp_path),
        ]
    )
    assert code == 1


def test_llm_mode_refuses_to_start_without_ollama(monkeypatch, capsys):
    monkeypatch.setattr(cli, "ollama_available", lambda url, model: (False, "Ollama not reachable"))
    assert cli.main(["x", "--url", "https://example.org/"]) == 2
    err = capsys.readouterr().err
    assert "Ollama not reachable" in err and "--offline" in err


def test_invalid_limits_are_reported_by_argparse(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["x", "--url", "https://example.org/", "--offline", "--delay", "5", "1"])
    assert exit_info.value.code == 2
    assert "delay_range must satisfy" in capsys.readouterr().err


def test_build_components_selects_the_stack():
    config = ScoutConfig()
    policy, extractor, judge = cli.build_components(config, offline=True)
    assert isinstance(policy, HeuristicPolicy) and isinstance(extractor, HeuristicExtractor) and judge.llm is None
    policy, extractor, judge = cli.build_components(config, offline=False)
    assert isinstance(policy, OllamaPolicy) and isinstance(extractor, HybridExtractor) and judge.llm is not None
    _, extractor, _ = cli.build_components(config, offline=False, extractor="llm")
    assert isinstance(extractor, OllamaExtractor)
    with pytest.raises(ValueError, match="unknown extractor"):
        cli.build_components(config, offline=False, extractor="magic")


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [({"max_steps": 0}, "max_steps"), ({"domain_page_limit": 0}, "page limits"), ({"delay_range": (-1, 1)}, "delay")],
)
def test_config_validation(kwargs, message):
    with pytest.raises(ValueError, match=message):
        ScoutConfig(**kwargs)
