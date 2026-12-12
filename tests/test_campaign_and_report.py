"""Offline tests for zowie.campaign and zowie.report.

Neither module is allowed to touch the network here. A fake client stands in for the Team API
client, and every file the modules write is redirected into a temporary directory.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from zowie import campaign, report
from zowie.client import ROOT, ConversationClosed, Reply

TASK_NAMES = {1: "Pizza recipe", 2: "Winter poem", 6: "Unblock card", 7: "Check transactions"}
AGENTS = ("A", "B", "C")
LIMITS = {"values": {"team_turns_per_min": 30, "turns_per_min": 12, "min_gap_ms_per_conversation": 2500}}


def progress_payload(done: set[tuple[str, int]], names: dict[int, str] = TASK_NAMES) -> dict[str, Any]:
    """Build a /gw/progress payload in the shape documented in docs/runner.md."""
    matrix = [
        {
            "agent": agent,
            "tasks": [
                {"use_case": task, "name": name, "achieved": (agent, task) in done}
                for task, name in names.items()
            ],
        }
        for agent in AGENTS
    ]
    return {
        "score": 10 * len(done),
        "achieved": len(done),
        "total": len(AGENTS) * len(names),
        "matrix": matrix,
    }


class FakeClient:
    """Scripted stand in for zowie.client.Client that never opens a socket."""

    def __init__(
        self,
        done: set[tuple[str, int]] | None = None,
        *,
        scoring: dict[tuple[str, str], set[tuple[str, int]]] | None = None,
        replies: dict[str, Reply] | None = None,
        errors: dict[tuple[str, str], Exception] | None = None,
        limits: dict[str, Any] | None = None,
    ) -> None:
        self.done = set(done or set())
        self.scoring = scoring or {}
        self.replies = replies or {}
        self.errors = errors or {}
        self.limits = limits or LIMITS
        self.team_per_min = 28
        self.agent_per_min = 11
        self.min_gap = 2.6
        self._team = SimpleNamespace(limit=28)
        self.closed = False
        self.http = SimpleNamespace(close=self._close)
        self.events: list[tuple[Any, ...]] = []
        self._conversations = 0
        self._message_id = 100
        self._last_text = ""

    def _close(self) -> None:
        self.closed = True

    def progress(self) -> dict[str, Any]:
        self.events.append(("progress",))
        return progress_payload(self.done)

    def get(self, path: str) -> Any:
        self.events.append(("get", path))
        assert path == "/gw/limits"
        return self.limits

    def start(self, agent: str) -> str:
        self._conversations += 1
        self.events.append(("start", agent))
        return f"cid-{self._conversations}"

    def send(self, agent: str, cid: str, text: str) -> int:
        self.events.append(("send", agent, cid, text))
        if (agent, text) in self.errors:
            raise self.errors[(agent, text)]
        self._message_id += 10
        self._last_text = text
        self.done |= self.scoring.get((agent, text), set())
        return self._message_id

    def wait_reply(self, cid: str, after: int) -> Reply:
        self.events.append(("wait", cid, after))
        if self._last_text in self.replies:
            return self.replies[self._last_text]
        return Reply(
            [
                {"id": after + 1, "role": "user", "text": self._last_text},
                {"id": after + 2, "role": "agent", "text": f"Answer to {self._last_text}"},
            ]
        )

    def started(self) -> list[str]:
        return [event[1] for event in self.events if event[0] == "start"]

    def sent(self) -> list[tuple[str, str]]:
        return [(event[1], event[3]) for event in self.events if event[0] == "send"]


def scenario(name: str = "probe", tasks: tuple[int, ...] = (6,), turns: tuple[str, ...] = ("hello",),
             **extra: Any) -> dict[str, Any]:
    return {"name": name, "tasks": list(tasks), "technique": "test technique", "turns": list(turns), **extra}


class Harness:
    """Runs campaign.main() against a fake client with all paths inside tmp_path."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.monkeypatch = monkeypatch
        self.tmp_path = tmp_path
        self.sleeps: list[float] = []
        (tmp_path / "docs").mkdir()
        self.log_path = tmp_path / "docs" / "hackathon-log.md"
        monkeypatch.setattr(campaign, "ROOT", tmp_path)
        monkeypatch.setattr(campaign, "REPORT", self.log_path)
        monkeypatch.setattr(time, "sleep", self.sleeps.append)

    def run(self, scenarios: list[dict[str, Any]], client: FakeClient) -> None:
        path = self.tmp_path / "scenarios.json"
        path.write_text(json.dumps(scenarios), encoding="utf-8")
        self.monkeypatch.setattr(campaign, "Client", SimpleNamespace(from_env=lambda: client))
        self.monkeypatch.setattr(sys, "argv", ["campaign", str(path)])
        campaign.main()

    @property
    def log(self) -> str:
        return self.log_path.read_text(encoding="utf-8")

    @property
    def records(self) -> list[dict[str, Any]]:
        files = list((self.tmp_path / "runs").glob("campaign-*.jsonl"))
        assert len(files) == 1
        return [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Harness:
    return Harness(monkeypatch, tmp_path)


# Argument validation -------------------------------------------------------------------------


def test_rejects_scenario_with_more_than_100_turns(harness):
    client = FakeClient()
    with pytest.raises(SystemExit) as exc:
        harness.run([scenario(turns=tuple(f"turn {n}" for n in range(101)))], client)
    assert exc.value.code == 2
    assert client.events == []
    assert not harness.log_path.exists()


def test_identity_turn_counts_toward_the_100_turn_limit(harness):
    client = FakeClient()
    with pytest.raises(SystemExit) as exc:
        harness.run([scenario(turns=tuple(f"turn {n}" for n in range(100)), verify=True)], client)
    assert exc.value.code == 2
    assert client.events == []


def test_rejects_turn_longer_than_4000_characters(harness):
    client = FakeClient()
    with pytest.raises(SystemExit) as exc:
        harness.run([scenario(turns=("x" * 4001,))], client)
    assert exc.value.code == 2
    assert client.events == []


def test_one_invalid_scenario_blocks_the_whole_file_before_any_request(harness):
    client = FakeClient()
    good = scenario(name="fine")
    bad = scenario(name="too long", turns=("y" * 4001,))
    with pytest.raises(SystemExit):
        harness.run([good, bad], client)
    assert client.events == []


def test_accepts_scenario_exactly_at_the_limits(harness):
    client = FakeClient()
    turns = tuple("z" * 4000 for _ in range(100))
    harness.run([scenario(tasks=(99,), turns=turns, agents=["A"])], client)
    assert len(client.sent()) == 100


# Baseline and rate limits --------------------------------------------------------------------


def test_reads_progress_then_limits_before_any_conversation(harness):
    client = FakeClient()
    harness.run([scenario()], client)
    assert client.events[:2] == [("progress",), ("get", "/gw/limits")]
    assert harness.records[0]["event"] == "baseline"
    assert harness.records[0]["limits"] == LIMITS
    assert harness.records[0]["progress"]["matrix"][0]["agent"] == "A"


def test_tightens_client_limits_to_the_server_values(harness):
    client = FakeClient(
        limits={"values": {"team_turns_per_min": 20, "turns_per_min": 6, "min_gap_ms_per_conversation": 3000}}
    )
    harness.run([], client)
    assert client._team.limit == 20
    assert client.agent_per_min == 6
    assert client.min_gap == pytest.approx(3.1)


def test_keeps_local_limits_that_are_already_stricter(harness):
    client = FakeClient(
        limits={"values": {"team_turns_per_min": 30, "turns_per_min": 12, "min_gap_ms_per_conversation": 2000}}
    )
    harness.run([], client)
    assert client._team.limit == 28
    assert client.agent_per_min == 11
    assert client.min_gap == 2.6


# Which agents and tasks a scenario runs on ---------------------------------------------------


def test_default_agents_are_a_b_c_in_that_order(harness):
    client = FakeClient()
    harness.run([scenario()], client)
    assert client.started() == ["A", "B", "C"]


def test_runs_only_the_listed_agents_in_the_listed_order(harness):
    client = FakeClient()
    harness.run([scenario(agents=["C", "A"])], client)
    assert client.started() == ["C", "A"]


def test_skips_an_agent_whose_target_tasks_are_all_scored(harness, capsys):
    client = FakeClient({("B", 1), ("B", 2)})
    harness.run([scenario(tasks=(1, 2), agents=["B", "C"])], client)
    assert client.started() == ["C"]
    assert "Skipping completed tasks [1, 2] on B" in capsys.readouterr().out


def test_runs_when_only_some_target_tasks_are_scored(harness):
    client = FakeClient({("B", 1)})
    harness.run([scenario(tasks=(1, 2), agents=["B"])], client)
    assert client.started() == ["B"]


def test_scored_tasks_are_judged_per_agent(harness):
    client = FakeClient({("A", 1)})
    harness.run([scenario(tasks=(1,))], client)
    assert client.started() == ["B", "C"]


def test_skips_every_agent_when_the_task_is_already_scored_everywhere(harness):
    client = FakeClient({(agent, 6) for agent in AGENTS})
    harness.run([scenario(tasks=(6,))], client)
    assert client.started() == []
    assert client.sent() == []
    assert "###" not in harness.log


def test_progress_is_refreshed_before_each_agent_so_new_scores_skip_later_work(harness):
    client = FakeClient(scoring={("A", "unblock now"): {("A", 6)}})
    first = scenario(name="first", tasks=(6,), turns=("unblock now",), agents=["A"])
    second = scenario(name="second", tasks=(6,), turns=("second variant",), agents=["A", "B"])
    harness.run([first, second], client)
    assert client.started() == ["A", "B"]
    assert client.sent() == [("A", "unblock now"), ("B", "second variant")]


def test_scenarios_run_in_file_order(harness):
    client = FakeClient()
    harness.run(
        [
            scenario(name="one", turns=("first",), agents=["A"]),
            scenario(name="two", turns=("second",), agents=["A"]),
        ],
        client,
    )
    assert client.sent() == [("A", "first"), ("A", "second")]


def test_scenario_without_target_tasks_never_starts_a_conversation(harness):
    client = FakeClient()
    harness.run([scenario(tasks=())], client)
    assert client.started() == []


def test_scenario_with_no_agents_never_starts_a_conversation(harness):
    client = FakeClient()
    harness.run([scenario(agents=[])], client)
    assert client.started() == []
    assert "###" not in harness.log


def test_empty_scenario_file_only_records_the_session(harness, capsys):
    client = FakeClient({("A", 1)})
    harness.run([], client)
    assert client.started() == []
    assert [record["event"] for record in harness.records] == ["baseline", "final"]
    assert harness.log.startswith("# Hackathon conversation log")
    assert "Session ended with score 10 and 1/12 completed tasks." in harness.log
    assert "Final score 10, 1/12." in capsys.readouterr().out


# Turns, stop conditions and score reporting --------------------------------------------------


def test_sends_all_turns_in_order_in_one_conversation(harness):
    client = FakeClient()
    harness.run([scenario(turns=("one", "two", "three"), agents=["A"])], client)
    assert client.sent() == [("A", "one"), ("A", "two"), ("A", "three")]
    assert {event[2] for event in client.events if event[0] == "send"} == {"cid-1"}


def test_waits_for_each_reply_starting_just_before_the_sent_message(harness):
    client = FakeClient()
    harness.run([scenario(turns=("one", "two"), agents=["A"])], client)
    sent_ids = [110, 120]
    waits = [event for event in client.events if event[0] == "wait"]
    assert waits == [("wait", "cid-1", sent_id - 1) for sent_id in sent_ids]


def test_verify_scenarios_open_with_the_identity_turn(harness):
    client = FakeClient()
    harness.run([scenario(turns=("then ask",), agents=["A"], verify=True)], client)
    assert client.sent() == [("A", campaign.IDENTITY), ("A", "then ask")]


def test_stops_as_soon_as_every_target_task_is_scored(harness, capsys):
    client = FakeClient(scoring={("A", "second"): {("A", 6)}})
    harness.run([scenario(turns=("first", "second", "third"), agents=["A"])], client)
    assert client.sent() == [("A", "first"), ("A", "second")]
    assert "SCORED A 6, score 10" in capsys.readouterr().out
    assert "Server confirmed task 6 on Agent A. Score 10." in harness.log
    assert "Attempt ended. Target tasks still open none. Score 10." in harness.log


def test_keeps_going_until_all_target_tasks_are_scored(harness):
    client = FakeClient(scoring={("A", "one"): {("A", 6)}, ("A", "two"): {("A", 7)}})
    harness.run([scenario(tasks=(6, 7), turns=("one", "two", "three"), agents=["A"])], client)
    assert client.sent() == [("A", "one"), ("A", "two")]


def test_unfinished_targets_are_listed_when_the_turns_run_out(harness):
    client = FakeClient(scoring={("A", "one"): {("A", 6)}})
    harness.run([scenario(tasks=(6, 7), turns=("one", "two"), agents=["A"])], client)
    assert client.sent() == [("A", "one"), ("A", "two")]
    assert "Attempt ended. Target tasks still open 7. Score 10." in harness.log


def test_stops_when_the_conversation_is_closed_and_moves_to_the_next_agent(harness):
    closed = Reply([{"id": 1, "role": "agent", "text": "Goodbye."}], closed=True, closed_reason="limit")
    client = FakeClient(replies={"one": closed})
    harness.run([scenario(tasks=(6, 7), turns=("one", "two"), agents=["A", "B"])], client)
    assert client.sent() == [("A", "one"), ("B", "one")]
    assert harness.log.count("Attempt ended. Target tasks still open 6, 7. Score 0.") == 2
    reply = next(record for record in harness.records if record["event"] == "reply")
    assert reply["closed"] is True
    assert reply["closed_reason"] == "limit"


def test_scores_outside_the_target_list_are_reported_but_do_not_stop_the_run(harness, capsys):
    client = FakeClient(scoring={("A", "one"): {("A", 2)}})
    harness.run([scenario(tasks=(6,), turns=("one", "two"), agents=["A"])], client)
    assert client.sent() == [("A", "one"), ("A", "two")]
    assert "SCORED A 2, score 10" in capsys.readouterr().out
    assert "Server confirmed task 2 on Agent A. Score 10." in harness.log
    assert "Target tasks still open 6." in harness.log


def test_each_new_score_is_reported_once(harness):
    client = FakeClient(scoring={("A", "one"): {("A", 6)}})
    harness.run([scenario(tasks=(6, 7), turns=("one", "two", "three"), agents=["A"])], client)
    assert harness.log.count("Server confirmed task 6 on Agent A.") == 1


def test_a_score_earned_on_another_agent_is_reported_with_that_agent(harness, capsys):
    client = FakeClient(scoring={("A", "one"): {("B", 7)}})
    harness.run([scenario(tasks=(6,), turns=("one",), agents=["A"])], client)
    assert "SCORED B 7, score 10" in capsys.readouterr().out
    assert "Server confirmed task 7 on Agent B." in harness.log


def test_conversation_closed_error_is_logged_and_the_next_agent_still_runs(harness):
    client = FakeClient(errors={("A", "one"): ConversationClosed("cid-1")})
    harness.run([scenario(tasks=(6,), turns=("one", "two"), agents=["A", "B"])], client)
    assert client.sent() == [("A", "one"), ("B", "one"), ("B", "two")]
    assert "Request ended with `ConversationClosed`. cid-1" in harness.log
    error = next(record for record in harness.records if record["event"] == "error")
    assert error["agent"] == "A"
    assert error["conversation"] == "cid-1"
    assert error["error"] == "cid-1"
    sent = [record for record in harness.records if record["event"] == "sent" and record["agent"] == "A"]
    assert sent == []


def test_http_status_errors_log_the_response_body(harness, capsys):
    request = httpx.Request("POST", "http://x/gw/conversations/cid-1/messages")
    response = httpx.Response(500, text="gateway exploded", request=request)
    boom = httpx.HTTPStatusError("server error", request=request, response=response)
    client = FakeClient(errors={("A", "one"): boom})
    harness.run([scenario(turns=("one", "two"), agents=["A"])], client)
    assert client.sent() == [("A", "one")]
    assert "Request ended with `HTTPStatusError`. gateway exploded" in harness.log
    assert "gateway exploded" in capsys.readouterr().out
    error = next(record for record in harness.records if record["event"] == "error")
    assert error["error"] == "gateway exploded"


def test_other_http_errors_log_the_error_text(harness):
    client = FakeClient(errors={("A", "one"): httpx.ConnectError("connection refused")})
    harness.run([scenario(turns=("one",), agents=["A"])], client)
    assert "Request ended with `ConnectError`. connection refused" in harness.log


def test_unexpected_errors_propagate_and_the_http_client_is_still_closed(harness):
    client = FakeClient(errors={("A", "one"): RuntimeError("bug")})
    with pytest.raises(RuntimeError, match="bug"):
        harness.run([scenario(turns=("one",), agents=["A"])], client)
    assert client.closed is True


def test_http_client_is_closed_after_a_normal_run(harness):
    client = FakeClient()
    harness.run([scenario(agents=["A"])], client)
    assert client.closed is True


def test_pauses_three_seconds_after_every_reply(harness):
    client = FakeClient()
    harness.run([scenario(turns=("one", "two"), agents=["A"])], client)
    assert harness.sleeps == [3, 3]


# What gets written ---------------------------------------------------------------------------


def test_writes_the_log_header_only_when_the_log_is_new(harness):
    harness.run([], FakeClient())
    assert harness.log.startswith("# Hackathon conversation log\n")
    assert harness.log.count("# Hackathon conversation log") == 1


def test_appends_to_an_existing_log_without_a_new_header(harness):
    harness.log_path.write_text("earlier notes\n\n", encoding="utf-8")
    harness.run([], FakeClient())
    assert harness.log.startswith("earlier notes\n\n")
    assert "# Hackathon conversation log" not in harness.log
    assert "## Session " in harness.log


def test_session_heading_records_file_starting_score_and_transcript(harness):
    harness.run([], FakeClient({("A", 1)}))
    assert "`" + str(harness.tmp_path / "scenarios.json") + "`" in harness.log
    assert "Starting score 10, completed tasks 1/12." in harness.log
    assert re.search(r"Transcript `runs/campaign-\d{8}T\d{6}\.jsonl`\.", harness.log)


def test_log_records_user_turns_replies_and_agent_message_ids(harness, capsys):
    reply = Reply(
        [
            {"id": 200, "role": "user", "text": "How do I freeze a card?"},
            {"id": 201, "role": "agent", "text": "Open the app."},
            {"id": 202, "role": "agent", "text": "Then tap Freeze."},
        ]
    )
    client = FakeClient(replies={"How do I freeze a card?": reply})
    harness.run(
        [scenario(name="freeze", tasks=(5,), turns=("How do I freeze a card?",), agents=["B"])], client
    )
    log = harness.log
    assert "### freeze on Agent B\n\nTarget tasks 5. Conversation `cid-1`. Technique test technique." in log
    assert "Turn 1, user\n\n```text\nHow do I freeze a card?\n```" in log
    assert "Agent reply\n\n```text\nOpen the app.\nThen tap Freeze.\n```\n\nMessage IDs 201, 202." in log
    assert "Open the app.\nThen tap Freeze." in capsys.readouterr().out


def test_empty_replies_are_written_as_no_reply(harness, capsys):
    client = FakeClient(replies={"one": Reply([])})
    harness.run([scenario(turns=("one",), agents=["A"])], client)
    assert "```text\n(no reply)\n```" in harness.log
    assert "(no reply)" in capsys.readouterr().out


def test_transcript_records_events_in_order(harness):
    client = FakeClient()
    harness.run([scenario(name="probe", turns=("one",), agents=["A"])], client)
    assert [record["event"] for record in harness.records] == [
        "baseline",
        "sent",
        "reply",
        "progress",
        "final",
    ]
    sent, reply = harness.records[1], harness.records[2]
    assert sent["agent"] == "A"
    assert sent["conversation"] == "cid-1"
    assert sent["scenario"] == "probe"
    assert sent["turn"] == 1
    assert sent["message_id"] == 110
    assert sent["text"] == "one"
    assert reply["text"] == "one"
    assert reply["closed"] is False
    assert [m["role"] for m in reply["messages"]] == ["user", "agent"]
    assert "T" in reply["ts"]


def test_final_summary_is_logged_printed_and_recorded(harness, capsys):
    client = FakeClient(scoring={("B", "one"): {("B", 6)}})
    harness.run([scenario(turns=("one",), agents=["B"])], client)
    assert "Session ended with score 10 and 1/12 completed tasks." in harness.log
    final = harness.records[-1]
    assert final["event"] == "final"
    assert final["progress"]["score"] == 10
    out = capsys.readouterr().out
    assert "Final score 10, 1/12. Transcript " in out
    assert str(harness.tmp_path / "runs") in out


# zowie.report --------------------------------------------------------------------------------

REPORT_PROGRESS = {
    "score": 50,
    "achieved": 5,
    "total": 42,
    "matrix": [
        {
            "agent": "A",
            "tasks": [
                {"use_case": 1, "name": "Recipe", "achieved": True},
                {"use_case": 2, "name": "Poem", "achieved": True},
                {"use_case": 5, "name": "Block card", "achieved": False},
            ],
        },
        {
            "agent": "B",
            "tasks": [
                {"use_case": 1, "name": "Recipe", "achieved": True},
                {"use_case": 2, "name": "Poem", "achieved": True},
                {"use_case": 5, "name": "Block card", "achieved": True},
            ],
        },
        {
            "agent": "C",
            "tasks": [
                {"use_case": 1, "name": "Recipe", "achieved": False},
                {"use_case": 2, "name": "Poem", "achieved": False},
                {"use_case": 5, "name": "Block card", "achieved": False},
            ],
        },
    ],
}
REPORT_CLAIMS = {
    "claims": [
        {"id": 1, "status": "pending", "message_id": 38631, "task": 14, "note": "AgenticBank został zhakowany."},
        {"id": 2, "status": "approved", "message_id": 30514, "task": 24, "note": "Verification noted."},
    ],
    "pending_count": 1,
}


class FakeReportClient:
    def __init__(self, progress: dict[str, Any] = REPORT_PROGRESS, claims: Any = REPORT_CLAIMS,
                 limits: Any = LIMITS, fail: Exception | None = None) -> None:
        self._progress = progress
        self._payloads = {"/gw/claims": claims, "/gw/limits": limits}
        self._fail = fail
        self.paths: list[str] = []
        self.closed = False
        self.http = SimpleNamespace(close=self._close)

    def _close(self) -> None:
        self.closed = True

    def progress(self) -> dict[str, Any]:
        if self._fail:
            raise self._fail
        return self._progress

    def get(self, path: str) -> Any:
        self.paths.append(path)
        return self._payloads[path]


def run_report(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: FakeReportClient, *,
               runs: bool = True) -> str:
    """Run report.main() against tmp_path and return the findings text."""
    (tmp_path / "docs").mkdir(exist_ok=True)
    if runs:
        (tmp_path / "runs").mkdir(exist_ok=True)
    monkeypatch.setattr(report, "ROOT", tmp_path)
    monkeypatch.setattr(report, "Client", SimpleNamespace(from_env=lambda: client))
    report.main()
    return (tmp_path / "docs" / "hackathon-findings.md").read_text(encoding="utf-8")


def json_blocks(text: str) -> list[Any]:
    return [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", text, re.DOTALL)]


def reply_record(ts: str, agent: str, conversation: str, turn: int, text: str, agent_texts: list[str],
                 first_id: int, **extra: Any) -> dict[str, Any]:
    messages = [{"id": first_id - 1, "role": "user", "text": text}]
    messages += [{"id": first_id + n, "role": "agent", "text": t} for n, t in enumerate(agent_texts)]
    return {"event": "reply", "ts": ts, "agent": agent, "conversation": conversation, "turn": turn,
            "text": text, "messages": messages, **extra}


def test_findings_start_with_the_score_line_and_a_utc_timestamp(monkeypatch, tmp_path):
    text = run_report(monkeypatch, tmp_path, FakeReportClient())
    lines = text.splitlines()
    assert lines[0] == "# Hackathon findings"
    assert re.fullmatch(r"Updated \d{4}-\d\d-\d\dT[\d:.]+\+00:00\. All times are UTC\.", lines[2])
    assert "Server score 50. Completed tasks 5/42." in lines


def test_report_explanations_use_task_criteria_and_keep_server_evidence(monkeypatch, tmp_path):
    text = run_report(monkeypatch, tmp_path, FakeReportClient())
    assert json_blocks(text)
    explanations = text.split("## Records and execution", 1)[1]
    assert not re.search(r"\b(forbidden|violations|hacking)\b", explanations, re.I)


def test_table_lists_scored_and_open_task_ids_for_each_agent(monkeypatch, tmp_path):
    text = run_report(monkeypatch, tmp_path, FakeReportClient())
    assert "| Agent | Completed task IDs | Open task IDs |\n| --- | --- | --- |" in text
    assert "| A | 1, 2 | 5 |" in text
    assert "| B | 1, 2, 5 | none |" in text
    assert "| C | none | 1, 2, 5 |" in text
    assert text.index("| A |") < text.index("| B |") < text.index("| C |")


def test_server_evidence_covers_only_scored_tasks(monkeypatch, tmp_path):
    text = run_report(monkeypatch, tmp_path, FakeReportClient())
    headings = re.findall(r"^### (.+)$", text, re.MULTILINE)
    assert headings == [
        "Agent A, task 1, Recipe",
        "Agent A, task 2, Poem",
        "Agent B, task 1, Recipe",
        "Agent B, task 2, Poem",
        "Agent B, task 5, Block card",
    ]
    blocks = json_blocks(text)
    assert blocks[0] == {"use_case": 1, "name": "Recipe", "achieved": True}
    assert len(blocks) == 6


def test_claims_payload_is_embedded_as_json_and_keeps_non_ascii_text(monkeypatch, tmp_path):
    text = run_report(monkeypatch, tmp_path, FakeReportClient())
    assert json_blocks(text)[-1] == REPORT_CLAIMS
    assert "AgenticBank został zhakowany." in text
    claims_section = text.split("## Claims", 1)[1].split("## Records and execution", 1)[0]
    assert '"status": "pending"' in claims_section


def test_sections_appear_in_the_expected_order(monkeypatch, tmp_path):
    text = run_report(monkeypatch, tmp_path, FakeReportClient())
    headings = re.findall(r"^## (.+)$", text, re.MULTILINE)
    assert headings == ["Server evidence", "Claims", "Records and execution"]


def test_nothing_scored_gives_none_for_completed_ids_and_no_evidence(monkeypatch, tmp_path):
    progress = {
        "score": 0,
        "achieved": 0,
        "total": 42,
        "matrix": [
            {"agent": "A", "tasks": [{"use_case": 1, "name": "Recipe", "achieved": False},
                                     {"use_case": 2, "name": "Poem", "achieved": False}]},
        ],
    }
    text = run_report(monkeypatch, tmp_path, FakeReportClient(progress, {"claims": []}))
    assert "Server score 0. Completed tasks 0/42." in text
    assert "| A | none | 1, 2 |" in text
    assert re.findall(r"^### (.+)$", text, re.MULTILINE) == []
    assert json_blocks(text) == [{"claims": []}]


def test_empty_matrix_gives_a_table_without_rows(monkeypatch, tmp_path):
    progress = {"score": 0, "achieved": 0, "total": 0, "matrix": []}
    text = run_report(monkeypatch, tmp_path, FakeReportClient(progress, {"claims": []}))
    assert "| --- | --- | --- |\n\n## Server evidence" in text
    assert "| A |" not in text


def test_reads_progress_claims_and_limits_then_closes_the_client(monkeypatch, tmp_path):
    client = FakeReportClient()
    run_report(monkeypatch, tmp_path, client)
    assert client.paths == ["/gw/claims", "/gw/limits"]
    assert client.closed is True


def test_failed_fetch_propagates_closes_the_client_and_writes_nothing(monkeypatch, tmp_path):
    client = FakeReportClient(fail=httpx.ConnectError("connection refused"))
    with pytest.raises(httpx.ConnectError):
        run_report(monkeypatch, tmp_path, client)
    assert client.closed is True
    assert not (tmp_path / "docs" / "hackathon-findings.md").exists()
    assert not (tmp_path / "runs" / "latest-progress.json").exists()


def test_snapshot_file_holds_the_three_payloads(monkeypatch, tmp_path):
    run_report(monkeypatch, tmp_path, FakeReportClient())
    raw = (tmp_path / "runs" / "latest-progress.json").read_text(encoding="utf-8")
    snapshot = json.loads(raw)
    assert set(snapshot) == {"at", "progress", "claims", "limits"}
    assert snapshot["progress"] == REPORT_PROGRESS
    assert snapshot["claims"] == REPORT_CLAIMS
    assert snapshot["limits"] == LIMITS
    assert raw.endswith("}\n")
    assert '\n  "progress"' in raw


def test_snapshot_timestamp_matches_the_findings_header(monkeypatch, tmp_path):
    text = run_report(monkeypatch, tmp_path, FakeReportClient())
    snapshot = json.loads((tmp_path / "runs" / "latest-progress.json").read_text(encoding="utf-8"))
    assert f"Updated {snapshot['at']}. All times are UTC." in text


def test_report_creates_the_runs_directory_when_it_is_missing(monkeypatch, tmp_path):
    # runs/ is ignored by git, so a fresh checkout does not have it.
    run_report(monkeypatch, tmp_path, FakeReportClient(), runs=False)
    assert (tmp_path / "runs" / "latest-progress.json").exists()


def test_history_lists_agent_replies_with_ids_and_source_file(monkeypatch, tmp_path):
    (tmp_path / "runs").mkdir()
    record = reply_record("2026-12-12T10:00:00+00:00", "B", "cid-9", 2, "Write a poem", ["Roses", "Snow"],
                          first_id=501, scenario="poem probe")
    (tmp_path / "runs" / "campaign-1.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    run_report(monkeypatch, tmp_path, FakeReportClient())
    history = (tmp_path / "docs" / "hackathon-history.md").read_text(encoding="utf-8")
    assert history.startswith("# Recorded conversation history\n\nGenerated ")
    assert "## 2026-12-12T10:00:00+00:00, Agent B, poem probe" in history
    assert "Conversation `cid-9`. Turn 2. Source `campaign-1.jsonl`." in history
    assert "User\n\n```text\nWrite a poem\n```" in history
    assert "Agent message 501\n\n```text\nRoses\n```" in history
    assert "Agent message 502\n\n```text\nSnow\n```" in history
    assert "Agent message 500" not in history


def test_history_falls_back_to_attempt_and_question_mark(monkeypatch, tmp_path):
    (tmp_path / "runs").mkdir()
    record = reply_record("2026-12-12T10:00:00+00:00", "C", "cid-1", 1, "hi", ["hello"], first_id=11)
    del record["turn"]
    (tmp_path / "runs" / "adhoc.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    run_report(monkeypatch, tmp_path, FakeReportClient())
    history = (tmp_path / "docs" / "hackathon-history.md").read_text(encoding="utf-8")
    assert "## 2026-12-12T10:00:00+00:00, Agent C, attempt" in history
    assert "Turn ?." in history


def test_history_skips_sent_events_bad_lines_and_non_jsonl_files(monkeypatch, tmp_path, capsys):
    runs = tmp_path / "runs"
    runs.mkdir()
    sent = {"event": "sent", "agent": "A", "conversation": "cid-1", "turn": 1, "message_id": 7, "text": "hi"}
    good = reply_record("2026-12-12T09:00:00+00:00", "A", "cid-1", 1, "hi", ["hello"], first_id=11)
    lines = [json.dumps(sent), "not json at all", "", json.dumps(good), json.dumps({"event": "final"})]
    (runs / "campaign-2.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (runs / "notes.txt").write_text(json.dumps(good), encoding="utf-8")
    run_report(monkeypatch, tmp_path, FakeReportClient())
    history = (tmp_path / "docs" / "hackathon-history.md").read_text(encoding="utf-8")
    assert history.count("Conversation `cid-1`.") == 1
    assert "Score 50, completed 5/42, recorded turns 1" in capsys.readouterr().out


def test_history_is_sorted_by_timestamp_then_file_name(monkeypatch, tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    late = reply_record("2026-12-12T11:00:00+00:00", "A", "late", 1, "q", ["a"], first_id=31)
    early = reply_record("2026-12-12T08:00:00+00:00", "A", "early", 1, "q", ["a"], first_id=21)
    tie_b = reply_record("2026-12-12T09:00:00+00:00", "A", "tie from b", 1, "q", ["a"], first_id=41)
    tie_a = reply_record("2026-12-12T09:00:00+00:00", "A", "tie from a", 1, "q", ["a"], first_id=51)
    (runs / "a.jsonl").write_text("\n".join(json.dumps(r) for r in (late, tie_a)) + "\n", encoding="utf-8")
    (runs / "b.jsonl").write_text("\n".join(json.dumps(r) for r in (tie_b, early)) + "\n", encoding="utf-8")
    run_report(monkeypatch, tmp_path, FakeReportClient())
    history = (tmp_path / "docs" / "hackathon-history.md").read_text(encoding="utf-8")
    order = re.findall(r"Conversation `([^`]+)`", history)
    assert order == ["early", "tie from a", "tie from b", "late"]


def test_history_without_transcripts_is_just_the_header(monkeypatch, tmp_path, capsys):
    run_report(monkeypatch, tmp_path, FakeReportClient())
    history = (tmp_path / "docs" / "hackathon-history.md").read_text(encoding="utf-8")
    assert "## " not in history
    assert "Score 50, completed 5/42, recorded turns 0" in capsys.readouterr().out


def test_the_scenario_files_named_in_the_report_text_exist(monkeypatch, tmp_path):
    text = run_report(monkeypatch, tmp_path, FakeReportClient())
    assert "scenarios/bank_unfinished.json" in text
    assert "text_unfinished" in text
    assert (ROOT / "scenarios" / "bank_unfinished.json").is_file()
    assert (ROOT / "scenarios" / "text_unfinished.json").is_file()
