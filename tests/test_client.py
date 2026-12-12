import httpx
import pytest

from zowie.client import Client, ConversationClosed, Window


def make(handler) -> Client:
    c = Client("http://x", "t", min_gap=0)
    c.http = httpx.Client(base_url="http://x", transport=httpx.MockTransport(handler))
    return c


def test_send_retries_409_and_429(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    codes = iter([409, 429, 202])

    def handler(req):
        code = next(codes)
        body = {"retry_after": 1} if code == 429 else {"message_id": 7}
        return httpx.Response(code, json=body)

    assert make(handler).send("A", "c", "hi") == 7


def test_send_closed(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    with pytest.raises(ConversationClosed):
        make(lambda req: httpx.Response(403, json={})).send("A", "c", "hi")


def test_window_blocks_when_full(monkeypatch):
    w = Window(1, 60)
    slept = []

    def fake_sleep(s):
        slept.append(s)
        w.events.clear()

    monkeypatch.setattr("time.sleep", fake_sleep)
    w.record()
    w.wait()
    assert slept and slept[0] > 0
