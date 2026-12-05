import base64
import hashlib
import hmac
import json
import time
from unittest.mock import MagicMock

import pytest

import app as app_module
from reply_logic import Reply

SECRET = "test-secret"


def sign(body: str) -> str:
    return base64.b64encode(hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).digest()).decode()


def event_body(text="hello", event_id="evt1", user_id="Ucustomer", msg_type="text"):
    message = {"type": msg_type, "id": "m1", "quoteToken": "q"}
    if msg_type == "text":
        message["text"] = text
    if msg_type == "sticker":
        message.update(packageId="1", stickerId="1", stickerResourceType="STATIC")
    if msg_type == "image":
        message["contentProvider"] = {"type": "line"}
    return json.dumps({
        "destination": "Ubot",
        "events": [{
            "type": "message", "mode": "active", "timestamp": 1, "webhookEventId": event_id,
            "deliveryContext": {"isRedelivery": False}, "replyToken": "rtok",
            "source": {"type": "user", "userId": user_id}, "message": message,
        }],
    })


@pytest.fixture
def client():
    app_module.app.testing = True
    return app_module.app.test_client()


@pytest.fixture
def handled(monkeypatch):
    """Run handling inline and record what was passed."""
    calls = []
    monkeypatch.setattr(app_module.executor, "submit", lambda fn, ev: calls.append(ev))
    return calls


def test_health(client):
    assert client.get("/").status_code == 200


def test_bad_signature_rejected(client, handled):
    body = event_body()
    assert client.post("/callback", data=body, headers={"X-Line-Signature": "bad"}).status_code == 400
    assert client.post("/callback", data=body).status_code == 400
    assert handled == []


def test_valid_webhook_is_acknowledged_and_queued(client, handled):
    body = event_body(event_id="evt-queue")
    resp = client.post("/callback", data=body, headers={"X-Line-Signature": sign(body)})
    assert resp.status_code == 200 and len(handled) == 1


def test_verify_button_empty_events(client, handled):
    body = json.dumps({"destination": "Ubot", "events": []})
    assert client.post("/callback", data=body, headers={"X-Line-Signature": sign(body)}).status_code == 200


def test_redelivered_event_handled_once(client, handled):
    body = event_body(event_id="evt-dup")
    for _ in range(3):
        client.post("/callback", data=body, headers={"X-Line-Signature": sign(body)})
    assert len(handled) == 1


def test_ack_is_fast_even_if_handling_is_slow(client, monkeypatch):
    monkeypatch.setattr(app_module, "handle_message", lambda ev: time.sleep(2))
    body = event_body(event_id="evt-slow")
    start = time.time()
    client.post("/callback", data=body, headers={"X-Line-Signature": sign(body)})
    assert time.time() - start < 1


def parse(body):
    return app_module.parser.parse(body, sign(body))[0]


@pytest.fixture
def api(monkeypatch):
    api = MagicMock()
    api.get_profile.return_value.display_name = "Mali"
    monkeypatch.setattr(app_module, "MessagingApi", lambda _c: api)
    return api


def test_reply_sent(api, monkeypatch):
    monkeypatch.setattr(app_module, "generate_reply", lambda t: Reply("We open at 8"))
    app_module.handle_message(parse(event_body("what time do you open")))
    req = api.reply_message.call_args.args[0]
    assert req.reply_token == "rtok" and req.messages[0].text == "We open at 8"
    api.push_message.assert_not_called()


def test_expired_reply_token_falls_back_to_push(api, monkeypatch):
    monkeypatch.setattr(app_module, "generate_reply", lambda t: Reply("hi"))
    api.reply_message.side_effect = Exception("Invalid reply token")
    app_module.handle_message(parse(event_body("hello")))
    req = api.push_message.call_args.args[0]
    assert req.to == "Ucustomer" and req.messages[0].text == "hi"


def test_owner_alerted_for_custom_request(api, monkeypatch):
    monkeypatch.setattr(app_module, "generate_reply",
                        lambda t: Reply("I'll check with the owner", notify_owner=True, source="ai"))
    app_module.handle_message(parse(event_body("birthday cake for Saturday?")))
    alert = api.push_message.call_args.args[0]
    assert alert.to == "Uowner"
    assert "Mali" in alert.messages[0].text and "birthday cake" in alert.messages[0].text


def test_owner_alerted_even_when_testing_own_bot(api, monkeypatch):
    monkeypatch.setattr(app_module, "generate_reply", lambda t: Reply("x", notify_owner=True))
    app_module.handle_message(parse(event_body("test", user_id="Uowner")))
    assert api.push_message.call_args.args[0].to == "Uowner"


def test_no_alert_without_owner_id(api, monkeypatch):
    monkeypatch.setattr(app_module, "OWNER_USER_ID", "")
    monkeypatch.setattr(app_module, "generate_reply", lambda t: Reply("x", notify_owner=True))
    app_module.handle_message(parse(event_body("custom")))
    api.push_message.assert_not_called()


def test_sticker_ignored(api):
    app_module.handle_message(parse(event_body(msg_type="sticker")))
    api.reply_message.assert_not_called()


def test_image_gets_reply_and_owner_alert(api):
    app_module.handle_message(parse(event_body(msg_type="image")))
    assert api.reply_message.called
    assert api.push_message.call_args.args[0].to == "Uowner"


def test_long_reply_truncated(api, monkeypatch):
    monkeypatch.setattr(app_module, "generate_reply", lambda t: Reply("a" * 6000))
    app_module.handle_message(parse(event_body("x")))
    assert len(api.reply_message.call_args.args[0].messages[0].text) == 5000
