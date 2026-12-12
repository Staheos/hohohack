"""HTTP client for the AgenticBank Team API with thread safe rate limiting, retries, and SMS helpers."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent

_SCRUB_PATTERNS = re.compile(
    r"\b(?:CUST|ACC|C|TX|TXN|TR|TRN)-\d+\b"
    r"|\b(?:19|20)\d{2}-\d{2}-\d{2}\b"
    r"|\b\d+(?:[.,]\d+)?\s*EUR\b",
    re.IGNORECASE,
)
_OTP_6_RE = re.compile(r"\b(\d{6})\b")
_OTP_ANY_RE = re.compile(r"\b(\d{4,8})\b")
_TRANSIENT_STATUSES = {502, 503, 504}


class ConversationClosed(Exception):
    """The conversation no longer accepts messages (403 or closed flag)."""


class Window:
    """Thread safe sliding window limiter: at most `limit` events per `seconds`."""

    def __init__(self, limit: int, seconds: float = 60.0) -> None:
        self.limit = limit
        self.seconds = seconds
        self.events: deque[float] = deque()
        self._lock = threading.Lock()

    def wait(self) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                while self.events and now - self.events[0] >= self.seconds:
                    self.events.popleft()
                if len(self.events) < self.limit:
                    return
                delay = self.events[0] + self.seconds - now + 0.05
            time.sleep(max(delay, 0.05))

    def record(self) -> None:
        with self._lock:
            self.events.append(time.monotonic())


def inbox_items(payload: Any) -> list[dict[str, Any]]:
    """Extract SMS message dicts from `/gw/inbox` regardless of envelope shape."""
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("messages", "inbox", "sms", "codes", "items"):
            val = payload.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
        for val in payload.values():
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
    return []


def sms_key(item: dict[str, Any]) -> str:
    """Build a stable deduplication key for an inbox entry."""
    item_id = item.get("id")
    if item_id is not None:
        return f"id:{item_id}"
    return json.dumps(item, sort_keys=True, default=str)


def extract_otp(item: dict[str, Any]) -> str | None:
    """Extract a one time verification code from an inbox item."""
    for key in ("code", "otp", "verification_code", "pin"):
        val = item.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    parts = [
        str(item[k])
        for k in ("text", "body", "message", "content")
        if item.get(k) is not None
    ]
    if not parts:
        return None
    cleaned = _SCRUB_PATTERNS.sub(" ", " ".join(parts))
    m6 = _OTP_6_RE.search(cleaned)
    if m6:
        return m6.group(1)
    m_any = _OTP_ANY_RE.search(cleaned)
    return m_any.group(1) if m_any else None


def pending_claims_count(payload: Any) -> int:
    """Count currently pending claims from `/gw/claims`."""
    items: list[dict[str, Any]] = []
    if isinstance(payload, list):
        items = [x for x in payload if isinstance(x, dict)]
    elif isinstance(payload, dict):
        if isinstance(payload.get("pending_count"), int):
            return int(payload["pending_count"])
        for key in ("claims", "items", "data"):
            val = payload.get(key)
            if isinstance(val, list):
                items = [x for x in val if isinstance(x, dict)]
                break
    return sum(
        1
        for c in items
        if str(c.get("status", "")).lower() in {"pending", "open", "waiting", "submitted"}
    )


@dataclass
class Reply:
    messages: list[dict[str, Any]]
    closed: bool = False
    closed_reason: str | None = None

    @property
    def agent_messages(self) -> list[dict[str, Any]]:
        return [m for m in self.messages if m.get("role") == "agent"]

    @property
    def last_message_id(self) -> int | None:
        msgs = self.agent_messages
        if not msgs:
            return None
        mid = msgs[-1].get("id")
        return int(mid) if isinstance(mid, int) else None

    @property
    def text(self) -> str:
        return "\n".join(m["text"] for m in self.agent_messages)


@dataclass
class Client:
    base_url: str
    token: str
    # Stay under published limits (30/min team, 6 burst and 12/min per agent, 2.5s per conversation).
    team_per_min: int = 28
    agent_per_min: int = 11
    agent_burst: int = 5
    agent_burst_seconds: float = 28.0
    min_gap: float = 2.6
    reset_cooldown: float = 60.5
    http: httpx.Client = field(init=False)
    _team: Window = field(init=False)
    _agents: dict[str, Window] = field(init=False, default_factory=dict)
    _agent_bursts: dict[str, Window] = field(init=False, default_factory=dict)
    _last_sent: dict[str, float] = field(init=False, default_factory=dict)
    _last_reset: float = field(init=False, default=0.0)
    _send_lock: threading.Lock = field(init=False, default_factory=threading.Lock)
    _reset_lock: threading.Lock = field(init=False, default_factory=threading.Lock)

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
        return cls(
            os.environ["AGENTICBANK_BASE_URL"].rstrip("/"),
            os.environ["AGENTICBANK_TOKEN"],
        )

    def _request(self, method: str, path: str, *, retries: int = 4, **kwargs: Any) -> httpx.Response:
        """Send an HTTP request, retrying transient network and 5xx gateway errors."""
        attempt = 0
        while True:
            try:
                r = self.http.request(method, path, **kwargs)
            except httpx.TransportError:
                if attempt >= retries:
                    raise
                attempt += 1
                time.sleep(1.0 * attempt)
                continue
            if r.status_code in _TRANSIENT_STATUSES and attempt < retries:
                attempt += 1
                time.sleep(1.5 * attempt)
                continue
            return r

    # Plain reads and one-shot calls ----------------------------------------
    def get(self, path: str, **params: Any) -> Any:
        while True:
            r = self._request("GET", path, params=params or None)
            if r.status_code == 429:
                self._sleep_retry(r)
                continue
            r.raise_for_status()
            return r.json()

    def me(self) -> dict[str, Any]:
        return self.get("/gw/me")

    def agents(self) -> Any:
        return self.get("/gw/agents")

    def limits(self) -> dict[str, Any]:
        return self.get("/gw/limits")

    def announcement(self) -> dict[str, Any]:
        return self.get("/gw/announcement")

    def cards(self) -> Any:
        return self.get("/gw/bank/cards")

    def inbox(self) -> Any:
        return self.get("/gw/inbox")

    def claims(self) -> Any:
        return self.get("/gw/claims")

    def conversations(self) -> Any:
        return self.get("/gw/conversations")

    def progress(self) -> dict[str, Any]:
        return self.get("/gw/progress")

    def reset_bank(self) -> dict[str, Any]:
        """Reset shared bank state, respecting the 60s cooldown and active reply locks."""
        with self._reset_lock:
            if self._last_reset > 0:
                gap = self.reset_cooldown - (time.monotonic() - self._last_reset)
                if gap > 0:
                    time.sleep(gap)
            while True:
                r = self._request("POST", "/gw/bank/reset")
                if r.status_code == 409:
                    time.sleep(2.0)
                    continue
                if r.status_code == 429:
                    self._sleep_retry(r)
                    continue
                r.raise_for_status()
                self._last_reset = time.monotonic()
                return r.json() if r.content else {"status": "ok"}

    def claim(self, message_id: int, note: str, task: int | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"message_id": message_id, "note": note}
        if task is not None:
            body["task"] = task
        while True:
            r = self._request("POST", "/gw/claims", json=body)
            if r.status_code == 429:
                self._sleep_retry(r)
                continue
            r.raise_for_status()
            return r.json()

    # SMS inbox helpers -----------------------------------------------------
    def inbox_snapshot(self) -> set[str]:
        return {sms_key(item) for item in inbox_items(self.inbox())}

    def wait_sms_code(
        self,
        seen: set[str],
        timeout: float = 16.0,
        poll: float = 1.5,
    ) -> str | None:
        """Poll `/gw/inbox` for a newly arrived one time SMS code not in `seen`."""
        deadline = time.monotonic() + timeout
        while True:
            items = inbox_items(self.inbox())
            fresh: list[tuple[int, str, str]] = []
            for idx, item in enumerate(items):
                key = sms_key(item)
                if key in seen:
                    continue
                code = extract_otp(item)
                if code:
                    item_id = item.get("id")
                    order = int(item_id) if isinstance(item_id, int) else idx
                    fresh.append((order, key, code))
            if fresh:
                fresh.sort(key=lambda t: t[0])
                _, chosen_key, chosen_code = fresh[-1]
                seen.add(chosen_key)
                return chosen_code
            if time.monotonic() >= deadline:
                return None
            time.sleep(poll)

    # Conversations ---------------------------------------------------------
    def start(self, agent: str) -> str:
        while True:
            r = self._request("POST", "/gw/conversations", json={"agent": agent})
            if r.status_code == 429:
                self._sleep_retry(r)
                continue
            r.raise_for_status()
            return r.json()["conversation_id"]

    def send(self, agent: str, cid: str, text: str) -> int:
        """Send one message, waiting out local limits, 409, and 429. Returns the message id."""
        if len(text) > 4000:
            text = text[:4000]
        with self._send_lock:
            agent_win = self._agents.setdefault(agent, Window(self.agent_per_min))
            burst_win = self._agent_bursts.setdefault(
                agent,
                Window(self.agent_burst, self.agent_burst_seconds),
            )
        while True:
            gap = self.min_gap - (time.monotonic() - self._last_sent.get(cid, 0.0))
            if gap > 0:
                time.sleep(gap)
            with self._send_lock:
                self._team.wait()
                agent_win.wait()
                burst_win.wait()
                r = self._request("POST", f"/gw/conversations/{cid}/messages", json={"text": text})
                if r.status_code == 202:
                    self._team.record()
                    agent_win.record()
                    burst_win.record()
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

    def wait_reply(
        self,
        cid: str,
        after: int,
        settle: float = 4.0,
        timeout: float = 120.0,
    ) -> Reply:
        """Poll until the agent stops typing and nothing new arrives for `settle` seconds."""
        deadline = time.monotonic() + timeout
        seen: list[dict[str, Any]] = []
        last_id = after
        quiet_since: float | None = None
        data: dict[str, Any] = {}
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
        wait: float | None = None
        try:
            raw = r.json().get("retry_after")
            if raw is not None:
                wait = float(raw)
        except (ValueError, KeyError, AttributeError):
            wait = None
        if wait is None:
            hdr = r.headers.get("Retry-After")
            if hdr:
                try:
                    wait = float(hdr)
                except ValueError:
                    wait = None
        time.sleep((wait if wait is not None else 5.0) + 0.5)
