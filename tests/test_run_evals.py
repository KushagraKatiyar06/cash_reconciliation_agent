"""Tests for the eval harness's orchestration: seed-range parsing, and that
one seed's crash doesn't lose another seed's results -- see
docs/evals.md and the real failure this guards against (a gateway
returning something the client didn't expect mid-run, which used to take
the whole `recon eval` process down with it).
"""

from __future__ import annotations

import pytest

from recon.agent.llm import LLMResponse, TextBlock
from recon.evals.run_evals import SeedRangeError, parse_seeds, run_evals, split_for


def test_parse_seeds_range():
    assert parse_seeds("4-6") == [4, 5, 6]


def test_parse_seeds_list():
    assert parse_seeds("4,5,6") == [4, 5, 6]


def test_parse_seeds_refuses_mixing_tuning_and_report():
    with pytest.raises(SeedRangeError):
        parse_seeds("2-5")


def test_parse_seeds_allows_pure_tuning_or_pure_report():
    assert parse_seeds("1-3") == [1, 2, 3]
    assert parse_seeds("4-13") == [4, 5, 6, 7, 8, 9, 10, 11, 12, 13]


def test_split_for():
    assert split_for([1, 2, 3]) == "tuning"
    assert split_for([4, 5]) == "report"
    assert split_for([3, 4]) == "custom"


class _FaultyClient:
    """Succeeds with a quick end_turn (no tool use) for long enough to let
    one seed's loop finish on its own (initial call + 2 nudges, then the
    loop gives up gracefully), then raises on every call after -- stands
    in for a gateway hiccup partway through a multi-seed eval run.
    """

    model = "faulty-test-model"

    def __init__(self, calls_before_failing: int = 3):
        self.calls = 0
        self._calls_before_failing = calls_before_failing

    def create(self, *, system, tools, messages):
        self.calls += 1
        if self.calls > self._calls_before_failing:
            raise RuntimeError("simulated gateway failure")
        return LLMResponse(content=[TextBlock(text="done")], stop_reason="end_turn")


def test_one_seed_failing_does_not_lose_the_others(tmp_path, monkeypatch):
    from recon import config

    monkeypatch.setattr(config, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(config, "KEYS_DIR", tmp_path / "keys")

    client = _FaultyClient()
    payload = run_evals([1, 2], client=client, out_dir=tmp_path / "evals")

    by_seed = {row["seed"]: row for row in payload["per_seed"]}
    assert by_seed[1]["error"] is None
    assert by_seed[1]["agent"] is not None  # seed 1's real results survive
    assert by_seed[2]["error"] is not None
    assert by_seed[2]["agent"] is None

    # And the file on disk reflects the same thing, not just the in-memory
    # return value -- it's written after every seed, not only at the end.
    written = list((tmp_path / "evals").glob("*.json"))
    assert len(written) == 1
