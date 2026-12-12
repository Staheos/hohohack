"""Rate limits, retries, resets and reply polling in zowie.client, driven by fakes.

Nothing here touches the network or really sleeps. HTTP goes through httpx.MockTransport and
time is a fake clock that only moves when the code under test calls sleep.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from zowie.client import Client, ConversationClosed, Window

START = 1000.0
# Limits loose enough to stay out of the way when a test is about something else.
LAX = {"team_per_min": 10_000, "agent_per_min": 10_000, "agent_burst": 10_000, "min_gap": 0.0}


class FakeClock:
    """A clock that advances only through sleep, so waits are visible and instant."""

    def __init__(self, start: float = START) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    # Replace the `time` module only inside zowie.client, so pytest and httpx keep the real one.
    monkeypatch.setattr("zowie.client.time", SimpleNamespace(monotonic=fake.monotonic, sleep=fake.sleep))
    return fake


@dataclass
class Call:
    at: float
    method: str
    path: str
    params: dict[str, str]


Outcome = Callable[[httpx.Request], httpx.Response] | Exception


class FakeBank:
    """Scripted HTTP transport. Outcomes are used in order, then `default`, then it fails loudly."""

    def __init__(
        self,
        clock: FakeClock,
        outcomes: list[Outcome] | None = None,
        default: Outcome | None = None,
    ) -> None:
        self.clock = clock
        self.outcomes = list(outcomes or [])
        self.default = default
        self.calls: list[Call] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(
            Call(self.clock.now, request.method, request.url.path, dict(request.url.params)),
        )
        if self.outcomes:
            outcome = self.outcomes.pop(0)
        elif self.default is not None:
            outcome = self.default
        else:
            raise AssertionError(f"unexpected request {request.method} {request.url.path}")
        if isinstance(outcome, Exception):
            raise outcome
        return outcome(request)


def make_client(bank: FakeBank, **limits: Any) -> Client:
    client = Client("http://x", "t", **limits)
    client.http.close()
    client.http = httpx.Client(base_url="http://x", transport=httpx.MockTransport(bank))
    return client


def lax(**overrides: Any) -> dict[str, Any]:
    return {**LAX, **overrides}


def status(
    code: int,
    body: Any = None,
    *,
    content: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> Callable[[httpx.Request], httpx.Response]:
    def build(request: httpx.Request) -> httpx.Response:
        if content is not None:
            return httpx.Response(code, content=content, headers=headers)
        return httpx.Response(code, json={} if body is None else body, headers=headers)

    return build


def accepted(message_id: int) -> Callable[[httpx.Request], httpx.Response]:
    return status(202, {"message_id": message_id})


def accepted_forever() -> Callable[[httpx.Request], httpx.Response]:
    counter = itertools.count(1)
    return lambda request: httpx.Response(202, json={"message_id": next(counter)})


def agent(message_id: int, text: str) -> dict[str, Any]:
    return {"id": message_id, "role": "agent", "text": text, "created_at": "2026-12-12T10:00:00Z"}


def user(message_id: int, text: str) -> dict[str, Any]:
    return {"id": message_id, "role": "user", "text": text, "created_at": "2026-12-12T10:00:00Z"}


def poll(
    messages: list[dict[str, Any]] | None = None,
    *,
    typing: bool = False,
    closed: bool = False,
    reason: str | None = None,
) -> Callable[[httpx.Request], httpx.Response]:
    body = {
        "messages": messages or [],
        "agent_typing": typing,
        "closed": closed,
        "closed_reason": reason,
    }
    return status(200, body)


# Published numbers --------------------------------------------------------------------------


def test_defaults_stay_just_under_the_published_limits():
    c = Client("http://x", "t")
    assert (c.team_per_min, c.agent_per_min, c.agent_burst) == (28, 11, 5)
    assert (c.agent_burst_seconds, c.min_gap, c.reset_cooldown) == (28.0, 2.6, 60.5)
    # team-api.md: 30 per minute for the team, 6 burst and 12 per minute per agent,
    # 2.5 seconds between messages in a conversation, one reset per 60 seconds.
    assert c.team_per_min < 30
    assert c.agent_burst < 6
    assert c.agent_per_min < 12
    assert c.min_gap > 2.5
    assert c.reset_cooldown > 60


# Window -------------------------------------------------------------------------------------


def test_window_lets_events_through_until_it_is_full(clock):
    w = Window(3, 10)
    for _ in range(3):
        w.wait()
        w.record()
    assert clock.sleeps == []
    assert len(w.events) == 3


def test_window_waits_for_the_oldest_event_to_expire(clock):
    w = Window(2, 10)
    w.record()
    clock.now += 3
    w.record()
    w.wait()
    # The oldest event is 3 seconds old, so 7 more plus the 0.05 safety margin.
    assert clock.sleeps == [pytest.approx(7.05)]
    assert clock.now == pytest.approx(START + 10.05)
    assert len(w.events) == 1


def test_window_forgets_events_older_than_its_span(clock):
    w = Window(1, 10)
    w.record()
    clock.now += 10
    w.wait()
    assert clock.sleeps == []
    assert len(w.events) == 0


# Send limits --------------------------------------------------------------------------------


def test_team_limit_counts_every_agent_and_waits_out_the_minute(clock):
    bank = FakeBank(clock, default=accepted_forever())
    c = make_client(bank)  # published defaults
    agents = [f"agent{i}" for i in range(6)]
    # 28 sends spread over six agents stay inside every per agent limit, so only the team limit bites.
    for i in range(28):
        c.send(agents[i % 6], f"conv{i}", "hello")
    assert clock.sleeps == []
    assert [call.at for call in bank.calls] == [START] * 28
    c.send(agents[4], "conv28", "hello")
    assert clock.sleeps == [pytest.approx(60.05)]
    assert bank.calls[-1].at == pytest.approx(START + 60.05)
    assert len(bank.calls) == 29


def test_agent_per_minute_limit_waits_but_other_agents_go_ahead(clock):
    bank = FakeBank(clock, default=accepted_forever())
    c = make_client(bank, **lax(agent_per_min=3))
    for i in range(3):
        c.send("A", f"a{i}", "hello")
    c.send("B", "b0", "hello")
    assert clock.sleeps == []
    c.send("A", "a3", "hello")
    assert clock.sleeps == [pytest.approx(60.05)]
    assert bank.calls[-1].at == pytest.approx(START + 60.05)


def test_agent_burst_window_allows_five_then_waits_28_seconds(clock):
    bank = FakeBank(clock, default=accepted_forever())
    c = make_client(bank, **lax(agent_burst=5, agent_burst_seconds=28.0))
    for i in range(5):
        c.send("A", f"a{i}", "hello")
    c.send("B", "b0", "hello")
    assert clock.sleeps == []
    c.send("A", "a5", "hello")
    assert clock.sleeps == [pytest.approx(28.05)]
    assert bank.calls[-1].at == pytest.approx(START + 28.05)


def test_agent_burst_window_frees_up_after_its_span(clock):
    bank = FakeBank(clock, default=accepted_forever())
    c = make_client(bank, **lax(agent_burst=5, agent_burst_seconds=28.0))
    for i in range(5):
        c.send("A", f"a{i}", "hello")
    clock.now += 28
    c.send("A", "a5", "hello")
    assert clock.sleeps == []


def test_messages_are_cut_to_4000_characters(clock):
    seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(len(json.loads(request.read())["text"]))
        return httpx.Response(202, json={"message_id": 1})

    bank = FakeBank(clock, default=handler)
    make_client(bank, **lax()).send("A", "c", "x" * 5000)
    assert seen == [4000]


# Gap between messages in one conversation ---------------------------------------------------


def test_messages_in_one_conversation_are_spaced_2_6_seconds_apart(clock):
    bank = FakeBank(clock, default=accepted_forever())
    c = make_client(bank)  # published defaults, min_gap 2.6
    for _ in range(3):
        c.send("A", "conv", "hello")
    times = [call.at for call in bank.calls]
    assert times[0] == START
    assert times[1] - times[0] == pytest.approx(2.6)
    assert times[2] - times[1] == pytest.approx(2.6)
    assert clock.sleeps == [pytest.approx(2.6), pytest.approx(2.6)]


def test_the_gap_is_per_conversation(clock):
    bank = FakeBank(clock, default=accepted_forever())
    c = make_client(bank)
    c.send("A", "one", "hello")
    c.send("A", "two", "hello")
    assert clock.sleeps == []
    assert [call.at for call in bank.calls] == [START, START]


def test_only_the_remaining_part_of_the_gap_is_slept(clock):
    bank = FakeBank(clock, default=accepted_forever())
    c = make_client(bank)
    c.send("A", "conv", "hello")
    clock.now += 1.0
    c.send("A", "conv", "hello")
    assert clock.sleeps == [pytest.approx(1.6)]
    clock.now += 10.0
    c.send("A", "conv", "hello")
    assert clock.sleeps == [pytest.approx(1.6)]


# 409 and 429 --------------------------------------------------------------------------------


def test_409_waits_1_5_seconds_and_does_not_count_toward_quota(clock):
    bank = FakeBank(clock, [status(409), status(409), accepted(7), accepted(8)])
    c = make_client(bank, **lax(team_per_min=2))
    assert c.send("A", "one", "hello") == 7
    assert clock.sleeps == [1.5, 1.5]
    # Two refused sends plus one accepted would already fill a window of two, so a second
    # accepted send going through without a window wait shows the refusals were not counted.
    assert c.send("A", "two", "hello") == 8
    assert clock.sleeps == [1.5, 1.5]
    assert len(bank.calls) == 4


def test_429_sleeps_retry_after_plus_half_a_second_and_is_not_counted(clock):
    bank = FakeBank(
        clock,
        [status(429, {"error": "team_limit", "retry_after": 7}), accepted(1), accepted(2), accepted(3)],
    )
    c = make_client(bank, **lax(team_per_min=2))
    assert c.send("A", "one", "hello") == 1
    assert clock.sleeps == [7.5]
    # The refused message left the window empty, so the second accepted send does not wait,
    assert c.send("A", "two", "hello") == 2
    assert clock.sleeps == [7.5]
    # and the third finds exactly two accepted messages in the window.
    assert c.send("A", "three", "hello") == 3
    assert clock.sleeps == [7.5, pytest.approx(60.05)]


@pytest.mark.parametrize(
    ("refusal", "expected_sleep"),
    [
        (status(429, {"retry_after": 7}), 7.5),
        (status(429, {"retry_after": 2.5}), 3.0),
        (status(429, {"retry_after": "4"}), 4.5),
        (status(429, content=b"slow down", headers={"Retry-After": "3"}), 3.5),
        (status(429, {"retry_after": 2}, headers={"Retry-After": "9"}), 2.5),
        (status(429, {"error": "team_limit"}, headers={"Retry-After": "soon"}), 5.5),
        (status(429, {"error": "team_limit"}), 5.5),
        (status(429, content=b""), 5.5),
    ],
)
def test_429_wait_comes_from_the_body_then_the_header_then_a_5_second_default(clock, refusal, expected_sleep):
    bank = FakeBank(clock, [refusal, accepted(1)])
    assert make_client(bank, **lax()).send("A", "c", "hello") == 1
    assert clock.sleeps == [expected_sleep]
    assert len(bank.calls) == 2


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.get("/gw/me"),
        lambda c: c.start("A"),
        lambda c: c.claim(1, "note"),
    ],
    ids=["get", "start", "claim"],
)
def test_other_calls_also_sleep_retry_after_on_429(clock, call):
    bank = FakeBank(
        clock,
        [status(429, {"retry_after": 2}), status(200, {"conversation_id": "abc"})],
    )
    call(make_client(bank, **lax()))
    assert clock.sleeps == [2.5]
    assert len(bank.calls) == 2


# 403 ----------------------------------------------------------------------------------------


def test_403_raises_conversation_closed_without_retrying_or_counting(clock):
    bank = FakeBank(clock, [status(403), accepted(1)])
    c = make_client(bank, **lax(team_per_min=1))
    with pytest.raises(ConversationClosed) as excinfo:
        c.send("A", "closed-conv", "hello")
    assert excinfo.value.args == ("closed-conv",)
    assert len(bank.calls) == 1
    assert clock.sleeps == []
    # The refused message did not use the single slot in the team window.
    assert c.send("A", "other-conv", "hello") == 1
    assert clock.sleeps == []


# Transient errors ---------------------------------------------------------------------------


@pytest.mark.parametrize("code", [502, 503, 504])
def test_send_retries_transient_gateway_errors_with_growing_pauses(clock, code):
    bank = FakeBank(clock, [status(code), status(code), accepted(1), accepted(2)])
    c = make_client(bank, **lax(team_per_min=2))
    assert c.send("A", "one", "hello") == 1
    assert clock.sleeps == [1.5, 3.0]
    assert len(bank.calls) == 3
    # The failed attempts were not counted: a window of two still has room for another send.
    assert c.send("A", "two", "hello") == 2
    assert clock.sleeps == [1.5, 3.0]


def test_send_retries_transport_errors_with_growing_pauses(clock):
    request = httpx.Request("POST", "http://x/gw/conversations/c/messages")
    bank = FakeBank(
        clock,
        [httpx.ConnectError("boom", request=request), httpx.ReadTimeout("slow", request=request), accepted(5)],
    )
    assert make_client(bank, **lax()).send("A", "c", "hello") == 5
    assert clock.sleeps == [1.0, 2.0]
    assert len(bank.calls) == 3


def test_transport_errors_are_raised_after_four_retries(clock):
    request = httpx.Request("POST", "http://x/gw/conversations/c/messages")
    bank = FakeBank(clock, [httpx.ConnectError("boom", request=request) for _ in range(5)])
    with pytest.raises(httpx.ConnectError):
        make_client(bank, **lax()).send("A", "c", "hello")
    assert len(bank.calls) == 5
    assert clock.sleeps == [1.0, 2.0, 3.0, 4.0]


def test_gateway_errors_are_raised_after_four_retries(clock):
    bank = FakeBank(clock, [status(503) for _ in range(5)])
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        make_client(bank, **lax()).send("A", "c", "hello")
    assert excinfo.value.response.status_code == 503
    assert len(bank.calls) == 5
    assert clock.sleeps == [1.5, 3.0, 4.5, 6.0]


@pytest.mark.parametrize("code", [400, 404, 500])
def test_other_errors_are_raised_at_once(clock, code):
    bank = FakeBank(clock, [status(code)])
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        make_client(bank, **lax()).send("A", "c", "hello")
    assert excinfo.value.response.status_code == code
    assert len(bank.calls) == 1
    assert clock.sleeps == []


def test_get_retries_transient_errors(clock):
    request = httpx.Request("GET", "http://x/gw/me")
    bank = FakeBank(
        clock,
        [httpx.ConnectError("boom", request=request), status(503), status(200, {"name": "team"})],
    )
    assert make_client(bank).get("/gw/me") == {"name": "team"}
    assert clock.sleeps == [1.0, 3.0]


# Bank reset ---------------------------------------------------------------------------------


def reset_calls(bank: FakeBank) -> list[Call]:
    return [call for call in bank.calls if call.path == "/gw/bank/reset"]


def test_first_reset_does_not_wait(clock):
    bank = FakeBank(clock, [status(200, {"status": "reset"})])
    assert make_client(bank).reset_bank() == {"status": "reset"}
    assert clock.sleeps == []
    assert [call.method for call in reset_calls(bank)] == ["POST"]


def test_second_reset_waits_out_the_rest_of_the_cooldown(clock):
    bank = FakeBank(clock, default=status(200, {"status": "reset"}))
    c = make_client(bank)
    c.reset_bank()
    clock.now += 10
    c.reset_bank()
    assert clock.sleeps == [pytest.approx(50.5)]
    first, second = reset_calls(bank)
    assert second.at - first.at == pytest.approx(60.5)


def test_reset_after_the_cooldown_does_not_wait(clock):
    bank = FakeBank(clock, default=status(200, {"status": "reset"}))
    c = make_client(bank)
    c.reset_bank()
    clock.now += 61
    c.reset_bank()
    assert clock.sleeps == []


def test_reset_waits_on_409_and_429_and_times_the_cooldown_from_the_success(clock):
    bank = FakeBank(
        clock,
        [status(409), status(429, {"retry_after": 3}), status(200, {"status": "reset"})],
        default=status(200, {"status": "reset"}),
    )
    c = make_client(bank)
    c.reset_bank()
    assert clock.sleeps == [2.0, 3.5]
    c.reset_bank()
    assert clock.sleeps[-1] == pytest.approx(60.5)


def test_reset_with_an_empty_body_reports_ok(clock):
    bank = FakeBank(clock, [status(200, content=b"")])
    assert make_client(bank).reset_bank() == {"status": "ok"}


def test_a_failed_reset_does_not_start_the_cooldown(clock):
    bank = FakeBank(clock, [status(500), status(200, {"status": "reset"})])
    c = make_client(bank)
    with pytest.raises(httpx.HTTPStatusError):
        c.reset_bank()
    c.reset_bank()
    assert clock.sleeps == []


# Polling after a send -----------------------------------------------------------------------


def message_polls(bank: FakeBank) -> list[Call]:
    return [call for call in bank.calls if call.path.endswith("/messages") and call.method == "GET"]


@pytest.mark.parametrize(
    ("kwargs", "settle"),
    [({}, 4.0), ({"settle": 2.0}, 2.0)],
    ids=["default 4 seconds", "custom 2 seconds"],
)
def test_wait_reply_stops_once_the_agent_has_been_quiet_for_the_settle_time(clock, kwargs, settle):
    bank = FakeBank(clock, [poll(typing=True), poll([agent(5, "hi")])], default=poll())
    reply = make_client(bank).wait_reply("conv", 4, **kwargs)
    polls = message_polls(bank)
    quiet_start = polls[1].at  # the first poll with a reply and no typing
    assert polls[-1].at - quiet_start >= settle
    assert polls[-2].at - quiet_start < settle
    assert reply.text == "hi"
    assert reply.closed is False


def test_wait_reply_waits_again_when_a_second_agent_message_arrives(clock):
    bank = FakeBank(
        clock,
        [poll([agent(5, "first")]), poll(), poll(), poll([agent(6, "second")])],
        default=poll(),
    )
    reply = make_client(bank).wait_reply("conv", 4)
    polls = message_polls(bank)
    quiet_start = polls[3].at  # the poll that delivered the second message
    assert polls[-1].at - quiet_start >= 4.0
    assert polls[-2].at - quiet_start < 4.0
    assert [m["id"] for m in reply.agent_messages] == [5, 6]
    assert reply.text == "first\nsecond"
    assert reply.last_message_id == 6


def test_wait_reply_restarts_the_quiet_time_when_the_agent_types_again(clock):
    bank = FakeBank(
        clock,
        [poll([agent(5, "a")]), poll(typing=True), poll(typing=True)],
        default=poll(),
    )
    make_client(bank).wait_reply("conv", 4)
    polls = message_polls(bank)
    quiet_start = polls[3].at  # the first poll after typing stopped
    assert polls[-1].at - quiet_start >= 4.0
    assert polls[-2].at - quiet_start < 4.0


def test_wait_reply_keeps_polling_while_there_is_no_agent_message(clock):
    # Our own message echoes back first, then more than 4 seconds pass with nothing from the agent.
    bank = FakeBank(
        clock,
        [poll([user(5, "hello")])] + [poll() for _ in range(5)] + [poll([agent(6, "late")])],
        default=poll(),
    )
    reply = make_client(bank).wait_reply("conv", 4)
    polls = message_polls(bank)
    assert polls[6].at - polls[0].at > 4.0
    assert reply.text == "late"
    assert [m["role"] for m in reply.messages] == ["user", "agent"]


def test_wait_reply_stops_at_once_when_the_conversation_closes_without_a_reply(clock):
    bank = FakeBank(clock, [poll(closed=True, reason="max messages")])
    reply = make_client(bank).wait_reply("conv", 4)
    assert len(message_polls(bank)) == 1
    assert clock.sleeps == []
    assert reply.messages == []
    assert reply.closed is True
    assert reply.closed_reason == "max messages"


def test_wait_reply_reports_a_close_that_comes_with_a_reply(clock):
    bank = FakeBank(clock, default=poll([agent(5, "bye")], closed=True, reason="done"))
    reply = make_client(bank).wait_reply("conv", 4)
    assert reply.text == "bye"
    assert reply.closed is True
    assert reply.closed_reason == "done"


def test_wait_reply_gives_up_at_the_timeout(clock):
    bank = FakeBank(clock, default=poll(typing=True))
    reply = make_client(bank).wait_reply("conv", 4, timeout=10.0)
    elapsed = clock.now - START
    assert 10.0 <= elapsed < 10.0 + 1.2 + 1e-6
    assert reply.messages == []
    assert reply.last_message_id is None


def test_wait_reply_asks_only_for_messages_after_the_last_one_it_saw(clock):
    bank = FakeBank(clock, [poll([agent(5, "a")]), poll(), poll([agent(6, "b")])], default=poll())
    make_client(bank).wait_reply("conv", 4)
    afters = [call.params["after"] for call in message_polls(bank)]
    assert afters[:4] == ["4", "5", "5", "6"]
    assert set(afters[3:]) == {"6"}


def test_wait_reply_does_not_duplicate_messages_the_server_repeats(clock):
    bank = FakeBank(clock, default=poll([user(4, "hello"), agent(5, "a")]))
    reply = make_client(bank).wait_reply("conv", 3)
    assert [m["id"] for m in reply.messages] == [4, 5]


def test_say_sends_then_polls_from_just_before_the_sent_message(clock):
    bank = FakeBank(
        clock,
        [accepted(10), poll([user(10, "hello"), agent(11, "hi there")])],
        default=poll(),
    )
    reply = make_client(bank, **lax()).say("A", "conv", "hello")
    assert [call.method for call in bank.calls[:2]] == ["POST", "GET"]
    assert bank.calls[0].path == "/gw/conversations/conv/messages"
    assert bank.calls[1].params == {"after": "9"}
    assert reply.text == "hi there"
    assert reply.last_message_id == 11
