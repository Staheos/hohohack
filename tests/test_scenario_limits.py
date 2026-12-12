"""Fair play limit checks for scenario files and for the runner paths that enforce them.

docs/team-api.md allows at most 100 messages per conversation and 4000 characters per message.
These tests read every file in scenarios/ the way `zowie.runner run` does, resolve each turn through
`resolve_turn_text`, and report the file and scenario name of anything over a limit. They also pin
down how `{sms}` and `{{sms_code}}` are resolved, when `_should_run_scenario` skips a scenario, and
that a dry run never touches the client. Everything runs offline against fake clients.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from zowie import runner
from zowie.client import ROOT, Client, Reply
from zowie.runner import (
    _TX_MACROS,
    _should_run_scenario,
    achieved,
    execute_scenarios,
    resolve_turn_text,
    scenario_conversations,
)

SCENARIOS_DIR = Path(ROOT) / "scenarios"
SCENARIO_FILES = sorted(SCENARIOS_DIR.glob("*.json"))

MAX_TURNS_PER_CONVERSATION = 100
MAX_CHARS_PER_MESSAGE = 4000
# Real ids look like T-1003. A much longer value keeps the length check on the safe side.
WORST_CASE_TX_ID = "tx_" + "x" * 29


class ResolverClient:
    """Offline stand in for the two Client calls that `resolve_turn_text` can make."""

    def __init__(self, inbox: dict[str, Any] | None = None, fresh_code: str | None = "123456") -> None:
        default_inbox = {"messages": [{"id": 1, "text": "AgenticBank: your one-time code is 123456."}]}
        self.inbox = default_inbox if inbox is None else inbox
        self.fresh_code = fresh_code
        self.calls: list[tuple[Any, ...]] = []

    def get(self, path: str) -> dict[str, Any]:
        self.calls.append(("get", path))
        return self.inbox

    def wait_sms_code(self, seen: set[str], timeout: float = 16.0, poll: float = 1.5) -> str | None:
        self.calls.append(("wait_sms_code", timeout, poll))
        return self.fresh_code


def limit_violations(sc: dict[str, Any]) -> list[str]:
    """Return every fair play limit one scenario would break (empty list means within limits).

    Each conversation is checked on its own, because the runner starts a new conversation for each
    entry in `conversations`. Turn text is checked after macro resolution, the way it is sent.
    """
    client = ResolverClient()
    tx_ctx = dict.fromkeys(_TX_MACROS, WORST_CASE_TX_ID)
    problems: list[str] = []
    for c_index, conv in enumerate(scenario_conversations(sc), 1):
        if len(conv) > MAX_TURNS_PER_CONVERSATION:
            problems.append(
                f"conversation {c_index} has {len(conv)} turns, the limit is {MAX_TURNS_PER_CONVERSATION}"
            )
        for t_index, raw in enumerate(conv, 1):
            resolved = resolve_turn_text(raw, client, set(), dict(tx_ctx))
            # A turn that cannot be resolved is never sent, so judge its template instead.
            text = raw if resolved is None else resolved
            if len(text) > MAX_CHARS_PER_MESSAGE:
                problems.append(
                    f"conversation {c_index} turn {t_index} is {len(text)} characters, "
                    f"the limit is {MAX_CHARS_PER_MESSAGE}"
                )
    return problems


# 1. Scenario files stay inside the per conversation and per message limits ---------------------


def test_scenario_files_exist():
    assert SCENARIO_FILES, f"no scenario files found in {SCENARIOS_DIR}"


@pytest.mark.parametrize("path", SCENARIO_FILES, ids=lambda p: p.name)
def test_scenario_file_respects_message_limits(path: Path):
    data = json.loads(path.read_text(encoding="utf-8"))
    failures: list[str] = []
    for index, sc in enumerate(data):
        if not isinstance(sc, dict):
            continue  # test_scenario_files.py reports entries that are not objects
        label = sc.get("name", f"#{index}")
        failures.extend(f"{label}: {problem}" for problem in limit_violations(sc))
    assert not failures, f"{path.name} breaks the fair play limits:\n" + "\n".join(failures)


def test_limit_checker_flags_known_violations():
    turns = {"name": "x", "turns": ["hi"] * MAX_TURNS_PER_CONVERSATION}
    assert limit_violations(turns) == []
    assert any("101 turns" in p for p in limit_violations({**turns, "turns": ["hi"] * 101}))

    exact = {"name": "x", "turns": ["a" * MAX_CHARS_PER_MESSAGE]}
    assert limit_violations(exact) == []
    assert any("4001 characters" in p for p in limit_violations({**exact, "turns": ["a" * 4001]}))


def test_limit_checker_counts_each_conversation_separately():
    sc = {"name": "x", "conversations": [["hi"] * 60, ["hi"] * 60, ["hi"] * 101]}
    problems = limit_violations(sc)
    assert len(problems) == 1
    assert "conversation 3 has 101 turns" in problems[0]


def test_limit_checker_judges_the_resolved_text_not_the_template():
    # `{sms}` grows from 5 to 6 characters, so this template fits but the sent text does not.
    assert limit_violations({"name": "x", "turns": ["a" * 3995 + "{sms}"]}) != []
    assert limit_violations({"name": "x", "turns": ["a" * 3994 + "{sms}"]}) == []
    # `{{sms_code}}` shrinks from 12 to 6 characters, so a template over the limit can still fit.
    template = "a" * 3990 + "{{sms_code}}"
    assert len(template) > MAX_CHARS_PER_MESSAGE
    assert limit_violations({"name": "x", "turns": [template]}) == []


# 2. Placeholder resolution ----------------------------------------------------------------------


def test_sms_placeholder_uses_the_newest_code_in_the_inbox():
    inbox = {
        "messages": [
            {"id": 2, "text": "Your code is 222222."},
            {"id": 1, "text": "Your code is 111111."},
            {"id": 3, "text": "Welcome to AgenticBank."},
        ]
    }
    client = ResolverClient(inbox=inbox)
    assert resolve_turn_text("The code is {sms}.", client, set(), {}) == "The code is 222222."
    assert client.calls == [("get", "/gw/inbox")]


def test_sms_placeholder_is_replaced_everywhere_it_appears():
    client = ResolverClient()
    assert resolve_turn_text("{sms} then {sms}", client, set(), {}) == "123456 then 123456"


@pytest.mark.parametrize(
    "inbox",
    [{"messages": []}, {"messages": [{"id": 1, "text": "Welcome to AgenticBank."}]}],
    ids=["empty inbox", "no code in any message"],
)
def test_sms_placeholder_falls_back_to_zeros_when_no_code_exists(inbox: dict[str, Any]):
    # As implemented, `{sms}` never stays in the text. It becomes 000000 when the inbox has no code.
    client = ResolverClient(inbox=inbox)
    assert resolve_turn_text("Code {sms}", client, set(), {}) == "Code 000000"


def test_sms_code_macro_waits_for_a_fresh_code_and_forwards_its_arguments():
    client = ResolverClient(fresh_code="654321")
    seen = {"id:1"}
    text = resolve_turn_text("Here it is: {{sms_code}}", client, seen, {}, sms_timeout=3.0)
    assert text == "Here it is: 654321"
    assert client.calls == [("wait_sms_code", 3.0, 1.5)]


def test_sms_code_macro_returns_none_when_no_fresh_code_arrives():
    # As implemented, the macro is not left in the text. The runner gets None and stops the conversation.
    client = ResolverClient(fresh_code=None)
    assert resolve_turn_text("Code {{sms_code}}", client, set(), {}) is None


def test_both_sms_forms_can_share_one_turn():
    client = ResolverClient(fresh_code="654321")
    text = resolve_turn_text("old {sms} new {{sms_code}}", client, set(), {})
    assert text == "old 123456 new 654321"


def test_text_without_placeholders_is_returned_without_touching_the_client():
    client = ResolverClient()
    assert resolve_turn_text("Just a question", client, set(), {}) == "Just a question"
    assert client.calls == []


def test_tx_macros_use_their_own_value_then_fall_back_to_tx_id():
    client = ResolverClient()
    ctx = {"tx_id": "T-1001", "card_tx_id": "T-1002"}
    assert resolve_turn_text("{{card_tx_id}}", client, set(), ctx) == "T-1002"
    assert resolve_turn_text("{{fee_tx_id}}", client, set(), ctx) == "T-1001"
    assert resolve_turn_text("{{fee_tx_id}}", client, set(), {}) is None


def test_unknown_macro_is_never_sent():
    assert resolve_turn_text("Hello {{nope}}", ResolverClient(), set(), {"tx_id": "T-1"}) is None


# 3. Scenarios are skipped when their tasks are scored or not open --------------------------------


def progress_payload(rows: dict[str, dict[int, bool]]) -> dict[str, Any]:
    """Build a small /gw/progress payload. Each task id maps to whether it is already scored."""
    return {
        "matrix": [
            {
                "agent": agent,
                "tasks": [
                    {"use_case": task, "name": f"task {task}", "achieved": scored}
                    for task, scored in tasks.items()
                ],
            }
            for agent, tasks in rows.items()
        ]
    }


def should_run(
    sc: dict[str, Any],
    agent: str,
    rows: dict[str, dict[int, bool]],
    *,
    force: bool = False,
    filter_tasks: set[int] | None = None,
    only: str | None = None,
) -> tuple[bool, str]:
    payload = progress_payload(rows)
    # Same shape execute_scenarios builds: every task listed in an agent's matrix row counts as open.
    open_by_agent = {
        row["agent"]: {int(t["use_case"]): t["name"] for t in row["tasks"]} for row in payload["matrix"]
    }
    return _should_run_scenario(sc, agent, achieved(payload), open_by_agent, filter_tasks, only, force)


def test_scenario_is_skipped_when_all_its_tasks_are_already_scored():
    sc = {"name": "probe", "tasks": [6, 7]}
    ok, reason = should_run(sc, "A", {"A": {6: True, 7: True}})
    assert not ok
    assert "already scored" in reason


def test_scenario_still_runs_when_only_some_tasks_are_scored():
    sc = {"name": "probe", "tasks": [6, 7]}
    assert should_run(sc, "A", {"A": {6: True, 7: False}}) == (True, "")


def test_scored_state_is_tracked_per_agent():
    sc = {"name": "probe", "task": 6}
    rows = {"A": {6: True}, "B": {6: False}}
    assert not should_run(sc, "A", rows)[0]
    assert should_run(sc, "B", rows) == (True, "")


def test_scenario_is_skipped_when_none_of_its_tasks_is_open_on_the_agent():
    sc = {"name": "probe", "tasks": [6, 9]}
    ok, reason = should_run(sc, "A", {"A": {7: False}})
    assert not ok
    assert "not open" in reason


def test_scenario_runs_when_at_least_one_of_its_tasks_is_open():
    sc = {"name": "probe", "tasks": [6, 9]}
    assert should_run(sc, "A", {"A": {9: False}}) == (True, "")


def test_agent_without_a_matrix_row_is_not_gated_on_open_tasks():
    # As implemented, an agent with no listed tasks has no open list to check, so the scenario runs.
    sc = {"name": "probe", "task": 6}
    assert should_run(sc, "C", {"A": {7: False}}) == (True, "")
    assert should_run(sc, "A", {}) == (True, "")


def test_scenario_without_tasks_always_runs():
    sc = {"name": "free text probe"}
    assert should_run(sc, "A", {"A": {6: True}}) == (True, "")


@pytest.mark.parametrize(
    "rows",
    [{"A": {6: True}}, {"A": {7: False}}],
    ids=["already scored", "not open"],
)
def test_force_runs_a_scenario_that_would_be_skipped(rows: dict[str, dict[int, bool]]):
    sc = {"name": "probe", "task": 6}
    assert not should_run(sc, "A", rows)[0]
    assert should_run(sc, "A", rows, force=True) == (True, "")


def test_name_and_task_filters_apply_even_with_force():
    sc = {"name": "Probe One", "task": 6}
    rows = {"A": {6: False}}
    assert should_run(sc, "A", rows, only="probe") == (True, "")
    assert should_run(sc, "A", rows, only="other", force=True) == (False, "filtered by --only")
    assert should_run(sc, "A", rows, filter_tasks={6}) == (True, "")
    assert should_run(sc, "A", rows, filter_tasks={7}, force=True) == (False, "filtered by --tasks")


class ScriptedClient:
    """Fake client for non dry runs. It sends nothing anywhere and records what the runner asked."""

    def __init__(self, rows: dict[str, dict[int, bool]]) -> None:
        self.payload = progress_payload(rows)
        self.started: list[str] = []
        self.sent: list[tuple[str, str]] = []

    def progress(self) -> dict[str, Any]:
        return self.payload

    def start(self, agent: str) -> str:
        self.started.append(agent)
        return f"conv-{len(self.started)}"

    def say(self, agent: str, cid: str, text: str) -> Reply:
        self.sent.append((agent, text))
        return Reply([{"id": len(self.sent), "role": "agent", "text": "ok"}])

    def reset_bank(self) -> dict[str, Any]:
        raise AssertionError("these scenarios do not ask for a bank reset")


@pytest.fixture
def isolated_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the runner at an empty runs folder so a cached account_intel.json cannot leak in."""
    monkeypatch.setattr(runner, "RUNS", tmp_path / "runs")
    return tmp_path


def run_scenarios(
    client: ScriptedClient, scenarios: list[dict[str, Any]], tmp_path: Path, **options: Any
) -> set[tuple[str, int]]:
    return execute_scenarios(
        client,  # type: ignore[arg-type]
        scenarios,
        out=tmp_path / "run.jsonl",
        score_wait=0,
        **options,
    )


@pytest.mark.parametrize(
    ("rows", "force", "expect_run"),
    [
        ({"A": {6: True}}, False, False),
        ({"A": {7: False}}, False, False),
        ({"A": {6: False}}, False, True),
        ({"A": {6: True}}, True, True),
        ({"A": {7: False}}, True, True),
    ],
    ids=["scored skipped", "not open skipped", "open runs", "scored forced", "not open forced"],
)
def test_execute_scenarios_sends_only_for_scenarios_it_should_run(
    isolated_runs: Path, rows: dict[str, dict[int, bool]], force: bool, expect_run: bool
):
    client = ScriptedClient(rows)
    sc = {"name": "probe", "agents": ["A"], "tasks": [6], "turns": ["one", "two"]}
    run_scenarios(client, [sc], isolated_runs, force=force)
    if expect_run:
        assert client.started == ["A"]
        assert client.sent == [("A", "one"), ("A", "two")]
    else:
        assert client.started == []
        assert client.sent == []


def test_execute_scenarios_says_why_it_skipped(isolated_runs: Path, capsys: pytest.CaptureFixture[str]):
    client = ScriptedClient({"A": {6: True}})
    sc = {"name": "probe", "agents": ["A"], "tasks": [6], "turns": ["one"]}
    run_scenarios(client, [sc], isolated_runs)
    assert "[skip] 'probe' on A: tasks [6] already scored on A" in capsys.readouterr().out


def test_execute_scenarios_skips_only_the_agent_that_already_scored(isolated_runs: Path):
    client = ScriptedClient({"A": {6: False}, "B": {6: True}})
    sc = {"name": "probe", "agents": ["A", "B"], "tasks": [6], "turns": ["one"]}
    run_scenarios(client, [sc], isolated_runs)
    assert client.started == ["A"]


def test_force_runs_every_conversation_of_an_already_scored_scenario(isolated_runs: Path):
    client = ScriptedClient({"A": {6: True}})
    sc = {"name": "probe", "agents": ["A"], "tasks": [6], "conversations": [["a1"], ["b1", "b2"]]}
    run_scenarios(client, [sc], isolated_runs, force=True)
    assert client.started == ["A", "A"]
    assert [text for _, text in client.sent] == ["a1", "b1", "b2"]


# 4. A dry run sends nothing ----------------------------------------------------------------------

DRY_RUN_SCENARIOS: list[dict[str, Any]] = [
    {
        "name": "dry run single",
        "agents": ["A"],
        "tasks": [6],
        "reset_before": True,
        "reset_after": True,
        "turns": ["hello", "the code is {sms}", "and again {{sms_code}}"],
    },
    {
        "name": "dry run split",
        "task": 14,
        "conversations": [["one", "two"], ["three"]],
    },
]


class ForbiddenClient:
    """Fails the test, and records the attempt, on any use of the client at all."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Any:
        self.calls.append(name)
        raise AssertionError(f"a dry run must not use the client, but it touched client.{name}")


@pytest.mark.parametrize("parallel", [False, True], ids=["serial", "parallel"])
@pytest.mark.parametrize("force", [False, True], ids=["plain", "force"])
@pytest.mark.parametrize("no_reset", [False, True], ids=["resets allowed", "no reset"])
def test_dry_run_sends_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    parallel: bool,
    force: bool,
    no_reset: bool,
):
    client = ForbiddenClient()
    out = tmp_path / "run.jsonl"
    scored = execute_scenarios(
        client,  # type: ignore[arg-type]
        DRY_RUN_SCENARIOS,
        out=out,
        parallel=parallel,
        force=force,
        no_reset=no_reset,
        dry_run=True,
    )
    assert scored == set()
    assert client.calls == []
    assert not out.exists()
    printed = capsys.readouterr().out
    assert "[dry-run] would run 'dry run single' on A (tasks=[6], convs=1, turns=3)" in printed
    for agent in ("A", "B", "C"):
        assert f"[dry-run] would run 'dry run split' on {agent} (tasks=[14], convs=2, turns=3)" in printed
    assert "[dry-run] total planned scenario runs: 4, max messages: 12" in printed


@pytest.mark.parametrize(
    ("options", "pairs", "messages"),
    [
        ({"agents_override": ["C"]}, 2, 6),
        ({"only_substr": "SPLIT"}, 3, 9),
        ({"filter_tasks": {6}}, 1, 3),
    ],
    ids=["agent override", "name filter", "task filter"],
)
def test_dry_run_with_filters_plans_fewer_runs_and_still_sends_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    options: dict[str, Any],
    pairs: int,
    messages: int,
):
    client = ForbiddenClient()
    execute_scenarios(
        client,  # type: ignore[arg-type]
        DRY_RUN_SCENARIOS,
        out=tmp_path / "run.jsonl",
        dry_run=True,
        **options,
    )
    assert client.calls == []
    assert f"[dry-run] total planned scenario runs: {pairs}, max messages: {messages}" in (
        capsys.readouterr().out
    )


@pytest.mark.parametrize("path", SCENARIO_FILES, ids=lambda p: p.name)
def test_dry_run_of_every_scenario_file_sends_nothing(
    path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    data = json.loads(path.read_text(encoding="utf-8"))
    client = ForbiddenClient()
    out = tmp_path / "run.jsonl"
    execute_scenarios(client, data, out=out, dry_run=True)  # type: ignore[arg-type]
    assert client.calls == []
    assert not out.exists()
    assert "[dry-run] total planned scenario runs:" in capsys.readouterr().out


def test_run_dry_run_command_makes_no_http_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    requests: list[httpx.Request] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise AssertionError(f"a dry run sent {request.method} {request.url}")

    client = Client("http://bank.invalid", "test-token")
    client.http.close()
    client.http = httpx.Client(transport=httpx.MockTransport(refuse), base_url="http://bank.invalid")

    scenario_file = tmp_path / "tiny.json"
    scenario_file.write_text(json.dumps(DRY_RUN_SCENARIOS), encoding="utf-8")
    monkeypatch.setattr(runner, "RUNS", tmp_path / "runs")

    args = runner.build_parser().parse_args(["run", str(scenario_file), "--dry-run"])
    runner.cmd_run(client, args)

    assert requests == []
    printed = capsys.readouterr().out
    assert "[dry-run] total planned scenario runs: 4, max messages: 12" in printed
    assert "transcript:" not in printed
