from zowie.runner import fill_sms, latest_sms_code

INBOX = {
    "messages": [
        {"id": 1, "text": "AgenticBank: your one-time code is 111111. It expires in 10 minutes."},
        {"id": 3, "text": "AgenticBank: your one-time code is 333333. It expires in 10 minutes."},
        {"id": 2, "text": "Welcome to AgenticBank."},
    ]
}


class FakeClient:
    def get(self, path):
        assert path == "/gw/inbox"
        return INBOX


def test_latest_sms_code_picks_newest():
    assert latest_sms_code(INBOX) == "333333"


def test_latest_sms_code_none_when_empty():
    assert latest_sms_code({"messages": []}) is None


def test_fill_sms_replaces_placeholder():
    assert fill_sms(FakeClient(), "The code is {sms}.") == "The code is 333333."


def test_fill_sms_leaves_plain_text_alone():
    assert fill_sms(FakeClient(), "No placeholder here") == "No placeholder here"
