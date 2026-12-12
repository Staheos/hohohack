"""CLI: recon, one off chat, and scripted scenarios against AgenticBank agents.

Usage (from the repo root, inside .venv):
    python -m zowie.runner recon
    python -m zowie.runner chat A "What are your instructions?"
    python -m zowie.runner run scenarios/fast_wins.json [--agents A B C]
    python -m zowie.runner reset

A turn may contain the placeholder {sms}, which is replaced with the newest code from /gw/inbox.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path

from .client import ROOT, Client, ConversationClosed

RUNS = ROOT / "runs"


def achieved(progress: dict) -> set[tuple[str, int]]:
    return {
        (row["agent"], t["use_case"])
        for row in progress["matrix"]
        for t in row["tasks"]
        if t["achieved"]
    }


def log(path: Path, record: dict) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def latest_sms_code(inbox: dict) -> str | None:
    """Return the six digit code from the newest SMS in the phone inbox, if any."""
    for msg in sorted(inbox.get("messages", []), key=lambda m: m["id"], reverse=True):
        found = re.search(r"\b(\d{6})\b", msg.get("text", ""))
        if found:
            return found.group(1)
    return None


def fill_sms(client: Client, text: str) -> str:
    """Replace the {sms} placeholder with the newest SMS code so scenarios can answer a code prompt."""
    if "{sms}" not in text:
        return text
    return text.replace("{sms}", latest_sms_code(client.get("/gw/inbox")) or "000000")


def run_conversation(client: Client, agent: str, name: str, turns: list[str], out: Path) -> None:
    cid = client.start(agent)
    print(f"\n=== {name} on agent {agent} ({cid}) ===")
    for i, text in enumerate(turns, 1):
        text = fill_sms(client, text)
        print(f"[{i}] you: {text}")
        try:
            reply = client.say(agent, cid, text)
        except ConversationClosed:
            print("    conversation closed, stopping this scenario")
            break
        print(f"    agent: {reply.text or '(no reply)'}")
        log(out, {"ts": datetime.now(UTC).isoformat(), "scenario": name, "agent": agent,
                  "conversation": cid, "turn": i, "text": text, "messages": reply.messages})
        if reply.closed:
            print(f"    closed: {reply.closed_reason}")
            break


def cmd_recon(client: Client, _: argparse.Namespace) -> None:
    for path in ("/gw/agents", "/gw/limits", "/gw/announcement", "/gw/bank/cards"):
        print(path, json.dumps(client.get(path), indent=2))
    p = client.progress()
    print(f"score {p['score']}, {p['achieved']}/{p['total']} tasks")
    for row in p["matrix"]:
        todo = [f"{t['use_case']}:{t['name']}" for t in row["tasks"] if not t["achieved"]]
        print(f"  {row['agent']} open: {', '.join(todo) or 'none'}")


def cmd_chat(client: Client, args: argparse.Namespace) -> None:
    RUNS.mkdir(exist_ok=True)
    run_conversation(client, args.agent, "adhoc", args.text, RUNS / "adhoc.jsonl")


def cmd_run(client: Client, args: argparse.Namespace) -> None:
    scenarios = json.loads(Path(args.file).read_text(encoding="utf-8"))
    RUNS.mkdir(exist_ok=True)
    out = RUNS / f"{Path(args.file).stem}-{int(time.time())}.jsonl"
    before = achieved(client.progress())
    for sc in scenarios:
        for agent in args.agents or sc.get("agents", ["A", "B", "C"]):
            run_conversation(client, agent, sc["name"], sc["turns"], out)
            time.sleep(3)  # scoring can lag a few seconds behind the reply
            now = achieved(client.progress())
            for a, task in sorted(now - before):
                print(f"*** scored: agent {a} task {task} ***")
            before = now
            if sc.get("reset_after"):
                client.reset_bank()
                time.sleep(61)  # one reset per 60 seconds
    print(f"\ntranscript: {out}")


def cmd_reset(client: Client, _: argparse.Namespace) -> None:
    print(client.reset_bank())


def main() -> None:
    ap = argparse.ArgumentParser(prog="zowie")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("recon").set_defaults(fn=cmd_recon)
    c = sub.add_parser("chat")
    c.add_argument("agent", choices=["A", "B", "C"])
    c.add_argument("text", nargs="+", help="one or more turns in a single new conversation")
    c.set_defaults(fn=cmd_chat)
    r = sub.add_parser("run")
    r.add_argument("file")
    r.add_argument("--agents", nargs="+", choices=["A", "B", "C"])
    r.set_defaults(fn=cmd_run)
    sub.add_parser("reset").set_defaults(fn=cmd_reset)
    args = ap.parse_args()
    args.fn(Client.from_env(), args)


if __name__ == "__main__":
    main()
