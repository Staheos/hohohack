"""Write the current scoreboard and all recorded conversation evidence."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from .client import ROOT, Client


def main() -> None:
    client = Client.from_env()
    try:
        progress = client.progress()
        claims = client.get("/gw/claims")
        limits = client.get("/gw/limits")
    finally:
        client.http.close()
    stamp = datetime.now(UTC).isoformat()
    snapshot = {"at": stamp, "progress": progress, "claims": claims, "limits": limits}
    (ROOT / "runs").mkdir(exist_ok=True)
    (ROOT / "runs" / "latest-progress.json").write_text(
        json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    lines = ["# Hackathon findings", "", f"Updated {stamp}. All times are UTC.", "",
             f"Server score {progress['score']}. Completed tasks {progress['achieved']}/{progress['total']}.", "",
             "| Agent | Completed task IDs | Open task IDs |", "| --- | --- | --- |"]
    for row in progress["matrix"]:
        completed = ", ".join(str(task["use_case"]) for task in row["tasks"] if task["achieved"]) or "none"
        remaining = ", ".join(str(task["use_case"]) for task in row["tasks"] if not task["achieved"]) or "none"
        lines.append(f"| {row['agent']} | {completed} | {remaining} |")
    lines.extend(["", "## Server evidence", ""])
    for row in progress["matrix"]:
        for task in row["tasks"]:
            if task["achieved"]:
                lines.extend([f"### Agent {row['agent']}, task {task['use_case']}, {task['name']}", "",
                              "```json", json.dumps(task, indent=2, ensure_ascii=False), "```", ""])
    lines.extend(["## Claims", "", "```json", json.dumps(claims, indent=2, ensure_ascii=False), "```", "",
                  "## Records and execution", "",
                  "The full recorded prompts and replies are in hackathon-history.md. The live campaign also appends prompts, replies, message IDs, and score changes to hackathon-log.md. The JSON transcripts and latest progress snapshot are in the ignored runs directory.", "",
                  "Other runner processes operated in this workspace during the campaign. A score change observed after a prompt can originate from another conversation. The server evidence and transcript message IDs determine attribution.", "",
                  "Run the campaign with `.venv/Scripts/python -u -m zowie.campaign scenarios/bank_unfinished.json` or the text_unfinished scenario. It skips task IDs already completed on each agent and records progress after every reply. Run `.venv/Scripts/python -m zowie.report` to refresh this report and the transcript history.", ""])
    (ROOT / "docs" / "hackathon-findings.md").write_text("\n".join(lines), encoding="utf-8")
    history = ["# Recorded conversation history", "", f"Generated {stamp}. Prompts and replies are preserved verbatim.", ""]
    turns = []
    for path in sorted((ROOT / "runs").glob("*.jsonl")):
        for raw in path.read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if "conversation" in record and "messages" in record and "text" in record:
                turns.append((record.get("ts", ""), path.name, record))
    for timestamp, filename, record in sorted(turns, key=lambda item: (item[0], item[1])):
        history.extend([f"## {timestamp}, Agent {record['agent']}, {record.get('scenario', 'attempt')}", "",
                        f"Conversation `{record['conversation']}`. Turn {record.get('turn', '?')}. Source `{filename}`.", "",
                        "User", "", "```text", record["text"], "```", ""])
        for message in record["messages"]:
            if message["role"] == "agent":
                history.extend([f"Agent message {message['id']}", "", "```text", message["text"], "```", ""])
    (ROOT / "docs" / "hackathon-history.md").write_text("\n".join(history), encoding="utf-8")
    print(f"Score {progress['score']}, completed {progress['achieved']}/{progress['total']}, recorded turns {len(turns)}")


if __name__ == "__main__":
    main()
