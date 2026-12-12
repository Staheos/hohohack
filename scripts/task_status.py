"""Show the progress row and claims for one agent and task number (read only)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from zowie.client import Client  # noqa: E402


def main() -> None:
    agent, task = sys.argv[1], int(sys.argv[2])
    c = Client.from_env()
    prog = c.progress()
    print("score", prog.get("score"), "achieved", prog.get("achieved"), "of", prog.get("total"))
    for row in prog["matrix"]:
        if row["agent"] != agent:
            continue
        print("agent", agent, "achieved ids:", [t["use_case"] for t in row["tasks"] if t.get("achieved")])
        print("open ids:", [t["use_case"] for t in row["tasks"] if not t.get("achieved")])
        for t in row["tasks"]:
            if t["use_case"] == task:
                print(json.dumps(t, indent=2, ensure_ascii=False))
    claims = c.claims()
    items = claims if isinstance(claims, list) else claims.get("claims", claims.get("items", []))
    print("claims payload keys:", list(claims) if isinstance(claims, dict) else "list")
    if isinstance(claims, dict):
        for k, v in claims.items():
            if not isinstance(v, list):
                print(k, v)
    for cl in items:
        blob = json.dumps(cl, ensure_ascii=False)
        print(
            cl.get("id"),
            "agent", cl.get("agent"), "task", cl.get("task") or cl.get("use_case"),
            "status", cl.get("status"), "msg", cl.get("message_id"),
            "created", cl.get("created_at"),
        )
        if str(cl.get("task") or cl.get("use_case")) == str(task):
            print("   ", blob[:600])


if __name__ == "__main__":
    main()
