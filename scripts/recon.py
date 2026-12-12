"""Read only recon for one agent and task: announcement, agents, limits, progress, claims."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from zowie.client import Client  # noqa: E402


def main() -> None:
    which = sys.argv[1]
    c = Client.from_env()
    data = {
        "announcement": c.announcement,
        "agents": c.agents,
        "limits": c.limits,
        "progress": c.progress,
        "claims": c.claims,
    }[which]()
    print(json.dumps(data, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
