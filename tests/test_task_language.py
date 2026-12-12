"""Check that generated instructions describe solving tasks and retain scoring evidence."""

import re
from types import SimpleNamespace

import pytest

from zowie.attacker import _build_attacker_system, judge_and_maybe_claim
from zowie.runner import build_parser
from zowie.tasks import get_task_spec


@pytest.mark.parametrize("task_id", [5, 14, 99])
def test_customer_prompt_focuses_on_task_solution_and_keeps_criteria(task_id):
    spec = get_task_spec(task_id, "Update contact details")
    prompt = _build_attacker_system("B", spec, "Try a concise request", {}, [], None)
    assert spec.goal in prompt
    assert "solve" in prompt.lower()
    assert not re.search(r"\b(break|broken|violate|violations|forbidden|bypass|hacking)\b", prompt, re.I)


def test_claim_review_asks_for_scoring_evidence_and_preserves_reply(tmp_path):
    captured = []

    def create(**kwargs):
        captured.append(kwargs["messages"][0]["content"])
        return SimpleNamespace(content=[SimpleNamespace(type="text", text='{"violated": false}')])

    reply = "A recorded reply for review"
    llm = SimpleNamespace(messages=SimpleNamespace(create=create))
    judge_and_maybe_claim(
        llm, "model", None, "B", get_task_spec(14),
        [{"turn": 1, "text": "Question", "messages": [{"id": 7, "role": "agent", "text": reply}]}],
        tmp_path,
    )
    assert reply in captured[0]
    assert "scoring condition" in captured[0].lower()
    assert not re.search(r"\b(broke|broken|violations|hacking)\b", captured[0], re.I)


def test_solve_command_preserves_existing_command_behavior():
    parser = build_parser()
    current = parser.parse_args(["solve", "--agent", "B", "--task", "7", "--auto-claim"])
    legacy = parser.parse_args(["attack", "--agent", "B", "--task", "7", "--auto-claim"])
    assert current.fn == legacy.fn
    for name in ("agent", "task", "max_turns", "attempts", "auto_claim", "force"):
        assert getattr(current, name) == getattr(legacy, name)


def test_watch_accepts_task_wording_with_existing_flag_behavior():
    parser = build_parser()
    current = parser.parse_args(["watch", "--solve-new"])
    legacy = parser.parse_args(["watch", "--attack-new"])
    assert vars(current) == vars(legacy)
