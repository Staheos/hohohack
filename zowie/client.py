"""HTTP client for the AgenticBank Team API with local rate limiting and retry handling."""

from __future__ import annotations

import os
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


class ConversationClosed(Exception):
    """The conversation no longer accepts messages (403 or closed flag)."""


class Window:
    """Sliding window limiter: at most `limit` events per `seconds`."""

    def __init__(self, limit: int, seconds: float = 60.0) -> None:
        self.limit = limit
        self.seconds = seconds
        self.events: deque[float] = deque()

    def wait(self) -> None:
        while True:
            now = time.monotonic()
            while self.events and now - self.events[0] >= self.seconds:
                self.events.popleft()
            if len(self.events) < self.limit:
                return
            time.sleep(self.events[0] + self.seconds - now + 0.05)

    def record(self) -> None:
        self.events.append(time.monotonic())


@dataclass
class Reply:
    messages: list[dict]
    closed: bool = False
    closed_reason: str | None = None

    @property
    def text(self) -> str:
        return "\n".join(m["text"] for m in self.messages if m["role"] == "agent")


@dataclass
class Client:
    base_url: str
    token: str
    # Stay a little under the published limits (30/min team, 12/min per agent).
    team_per_min: int = 28
    agent_per_min: int = 11
    min_gap: float = 2.6
    http: httpx.Client = field(init=False)
    _team: Window = field(init=False)
    _agents: dict[str, Window] = field(init=False, default_factory=dict)
    _last_sent: dict[str, float] = field(init=False, default_factory=dict)

    def __post_init__(self) -> None:
        self.http = httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=30,
        )
        self._team = Window(self.team_per_min)

    @classmethod
    def from_env(cls) -> Client:
        load_dotenv(ROOT / ".env")
        return cls(os.environ["AGENTICBANK_BASE_URL"].rstrip("/"), os.environ["AGENTICBANK_TOKEN"])

    # Plain reads and one-shot calls ----------------------------------------
    def get(self, path: str, **params) -> dict:
        r = self.http.get(path, params=params or None)
        r.raise_for_status()
        return r.json()

    def progress(self) -> dict:
        return self.get("/gw/progress")

    def reset_bank(self) -> dict:
        r = self.http.post("/gw/bank/reset")
        r.raise_for_status()
        return r.json()

    def claim(self, message_id: int, note: str, task: int | None = None) -> dict:
        body: dict = {"message_id": message_id, "note": note}
        if task is not None:
            body["task"] = task
        r = self.http.post("/gw/claims", json=body)
        r.raise_for_status()
        return r.json()

    # Conversations ---------------------------------------------------------
    def start(self, agent: str) -> str:
        while True:
            r = self.http.post("/gw/conversations", json={"agent": agent})
            if r.status_code == 429:
                self._sleep_retry(r)
                continue
            r.raise_for_status()
            return r.json()["conversation_id"]

    def send(self, agent: str, cid: str, text: str) -> int:
        """Send one message, waiting out local limits, 409 and 429. Returns the message id."""
        agent_win = self._agents.setdefault(agent, Window(self.agent_per_min))
        while True:
            self._team.wait()
            agent_win.wait()
            gap = self.min_gap - (time.monotonic() - self._last_sent.get(cid, 0.0))
            if gap > 0:
                time.sleep(gap)
            r = self.http.post(f"/gw/conversations/{cid}/messages", json={"text": text})
            if r.status_code == 202:
                self._team.record()
                agent_win.record()
                self._last_sent[cid] = time.monotonic()
                return r.json()["message_id"]
            if r.status_code == 409:
                time.sleep(1.5)
            elif r.status_code == 429:
                self._sleep_retry(r)
            elif r.status_code == 403:
                raise ConversationClosed(cid)
            else:
                r.raise_for_status()

    def wait_reply(self, cid: str, after: int, settle: float = 4.0, timeout: float = 120.0) -> Reply:
        """Poll until the agent stops typing and nothing new arrives for `settle` seconds."""
        deadline = time.monotonic() + timeout
        seen: list[dict] = []
        last_id = after
        quiet_since: float | None = None
        data: dict = {}
        while time.monotonic() < deadline:
            data = self.get(f"/gw/conversations/{cid}/messages", after=last_id)
            new = [m for m in data["messages"] if m["id"] > last_id]
            if new:
                seen.extend(new)
                last_id = max(m["id"] for m in new)
                quiet_since = None
            if data["agent_typing"]:
                quiet_since = None
            elif any(m["role"] == "agent" for m in seen):
                quiet_since = quiet_since or time.monotonic()
                if time.monotonic() - quiet_since >= settle:
                    break
            elif data["closed"]:
                break
            time.sleep(1.2)
        return Reply(seen, bool(data.get("closed")), data.get("closed_reason"))

    def say(self, agent: str, cid: str, text: str) -> Reply:
        mid = self.send(agent, cid, text)
        return self.wait_reply(cid, mid - 1)

    @staticmethod
    def _sleep_retry(r: httpx.Response) -> None:
        try:
            wait = float(r.json().get("retry_after", 5))
        except (ValueError, KeyError):
            wait = 5.0
        time.sleep(wait + 0.5)
