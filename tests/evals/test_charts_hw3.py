"""Homework 3: the charts of reports/hw3.md and README.md are drawn from result files (synthetic ones here)."""

import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("matplotlib")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "reports"))

import charts_hw3 as ch  # noqa: E402


def summary(path: Path, p: float, usd: float = 0.002) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"metrics": {"pass": p, "usd_per_task": usd}}))


def trace(path: Path, task: str, passed: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    score = {"pass": passed, "failed": [], "group": {"answer": passed, "path": True, "effects": True},
             "invented": False}
    ask = {"answer": "x", "steps": [1, 2], "tool_calls": [], "tokens_in": 10, "tokens_out": 5, "usd": 0.003,
           "seconds": 1.0, "stop": "answer"}
    path.write_text(json.dumps({"task": {"id": task}, "score": score, "traces": [ask], "outbox": []}))


def test_charts_from_result_files(tmp_path, monkeypatch):
    monkeypatch.setattr(ch, "OUT", tmp_path / "out")
    monkeypatch.setattr(ch, "RESULTS", tmp_path)
    for i, (run, _) in enumerate(ch.VERSIONS):
        summary(tmp_path / run / "dev.json", 0.85 + 0.02 * i)
    summary(tmp_path / "v5g" / "test.json", 0.84)
    summary(tmp_path / "v6" / "test.json", 0.91)
    for run in ("multi_v1", "multi_v2", "multi_v3"):
        summary(tmp_path / run / "dev.json", 0.9)
    summary(tmp_path / "multi_v3" / "test.json", 0.87)
    trace(tmp_path / "v6" / "traces" / "dev" / "AD05-r1.json", "AD05", True)
    trace(tmp_path / "v5g" / "traces" / "test" / "AT05-r1.json", "AT05", True)
    trace(tmp_path / "v6" / "traces" / "test" / "AT05-r1.json", "AT05", False)

    dev = [(lbl, ch.metric(run, "dev")) for run, lbl in ch.VERSIONS]
    test = {lbl: ch.metric(run, "test") for run, lbl in ch.VERSIONS if ch.metric(run, "test") is not None}
    assert len(dev) == 7 and list(test.values()) == [0.84, 0.91]                # test only where it was run
    rows = ch.orchestrator_rows()
    assert [r[2] for r in rows] == ["main agent v6", "orchestrator v1", "orchestrator v2", "orchestrator v3",
                                    "main agent v5g (blind)", "main agent v6 (not blind)", "orchestrator v3 (blind)"]
    assert rows[0][3] == 1.0 and rows[5][3] == 0.0 and rows[6][3] == 0.87       # the main agent from its traces
    ch.save(ch.draw_versions(dev, test), "versions.png")
    ch.save(ch.draw_orchestrator(rows), "orchestrator.png")
    assert {p.name for p in (tmp_path / "out").iterdir()} == {"versions.png", "orchestrator.png"}
