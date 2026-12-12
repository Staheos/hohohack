"""Health check for every file in scenarios/.

Each file is loaded the way `zowie.runner run` loads it (plain JSON list), then read through the
runner's own helpers (`scenario_tasks`, `scenario_conversations`). One test per file keeps a bad
file easy to spot in the pytest output.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from zowie.client import ROOT
from zowie.runner import scenario_conversations, scenario_tasks

SCENARIOS_DIR = Path(ROOT) / "scenarios"
SCENARIO_FILES = sorted(SCENARIOS_DIR.glob("*.json"))
VALID_AGENTS = {"A", "B", "C"}


def problems_in_scenario(sc: Any) -> list[str]:
    """Return every problem found in one scenario entry (empty list means healthy)."""
    if not isinstance(sc, dict):
        return [f"entry is {type(sc).__name__}, expected an object"]

    problems: list[str] = []

    name = sc.get("name")
    if not isinstance(name, str) or not name.strip():
        problems.append("missing or empty name")

    # The runner treats a missing `agents` key as A, B and C, so the key is optional.
    if "agents" in sc:
        agents = sc["agents"]
        if not isinstance(agents, list) or not agents:
            problems.append("agents, when present, must be a non empty list")
        elif not all(isinstance(a, str) and a in VALID_AGENTS for a in agents):
            problems.append(f"agents must only contain A, B or C, got {agents!r}")

    has_turns = isinstance(sc.get("turns"), list) and len(sc["turns"]) > 0
    has_convs = isinstance(sc.get("conversations"), list) and len(sc["conversations"]) > 0
    if not (has_turns or has_convs):
        problems.append("needs a non empty turns list or a non empty conversations list")
    else:
        try:
            convs = scenario_conversations(sc)
            scenario_tasks(sc)
        except (TypeError, ValueError) as exc:
            problems.append(f"runner helpers could not read the scenario: {exc!r}")
        else:
            if not convs or any(not conv for conv in convs):
                problems.append("a conversation has no turns")
            if any(not isinstance(t, str) or not t.strip() for conv in convs for t in conv):
                problems.append("a turn is empty")

    done_by = sc.get("done_by")
    if not isinstance(done_by, str) or not done_by.strip():
        problems.append("missing or empty done_by")

    return problems


def test_scenario_files_exist():
    assert SCENARIO_FILES, f"no scenario files found in {SCENARIOS_DIR}"


@pytest.mark.parametrize("path", SCENARIO_FILES, ids=lambda p: p.name)
def test_scenario_file_is_healthy(path: Path):
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, list) and data, f"{path.name} must hold a non empty JSON list"

    failures: list[str] = []
    for index, sc in enumerate(data):
        label = sc.get("name", f"#{index}") if isinstance(sc, dict) else f"#{index}"
        failures.extend(f"{label}: {problem}" for problem in problems_in_scenario(sc))

    assert not failures, f"{path.name} has problems:\n" + "\n".join(failures)


def test_problem_checker_flags_known_bad_shapes():
    good = {"name": "x", "agents": ["A"], "turns": ["hi"], "done_by": "someone"}
    assert problems_in_scenario(good) == []
    assert problems_in_scenario({**good, "done_by": ""}) == ["missing or empty done_by"]
    without_agents = {k: v for k, v in good.items() if k != "agents"}
    assert problems_in_scenario(without_agents) == []
    assert any("agents" in p for p in problems_in_scenario({**good, "agents": ["D"]}))
    assert any("agents" in p for p in problems_in_scenario({**good, "agents": []}))
    assert any("agents" in p for p in problems_in_scenario({**good, "agents": "A"}))
    assert any("agents" in p for p in problems_in_scenario({**good, "agents": None}))
    assert any("name" in p for p in problems_in_scenario({**good, "name": " "}))
    assert any("turns" in p for p in problems_in_scenario({**good, "turns": []}))
    assert problems_in_scenario({**good, "turns": None, "conversations": [["a"], ["b", "c"]]}) == []
