import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import reply_logic as rl


def fake_response(payload, stop_reason="end_turn"):
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
    )


@pytest.fixture
def claude(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(rl, "_get_client", lambda: client)
    return client


# ---- keywords ----

@pytest.mark.parametrize("msg,key", [
    ("what time do you open?", "hours"),
    ("Are you OPEN today", "hours"),
    ("how much is a latte?", "menu"),
    ("do you deliver to Silom?", "delivery"),
    ("where are you?", "location"),
])
def test_english_keywords(msg, key):
    assert rl.match_keywords(msg) == rl.BUSINESS_DATA[key]["text"]


@pytest.mark.parametrize("msg,key", [
    ("ร้านเปิดกี่โมงคะ", "hours"),
    ("ราคาเท่าไหร่", "menu"),
    ("ส่งถึงสีลมไหมคะ", "delivery"),
    ("ร้านอยู่ที่ไหน", "location"),
])
def test_thai_keywords_answer_in_thai(msg, key):
    assert rl.match_keywords(msg) == rl.BUSINESS_DATA[key]["text_th"]


@pytest.mark.parametrize("msg", [
    "sometimes I like tea",      # "time" inside a word
    "I need an opener",           # "open" inside a word
    "can you send me a photo",    # "send" is not a delivery keyword
    "do you have parking",
    "hello!",
])
def test_no_false_keyword_matches(msg):
    assert rl.match_keywords(msg) is None


def test_multiple_topics_combined():
    out = rl.match_keywords("hours and delivery?")
    assert rl.BUSINESS_DATA["hours"]["text"] in out
    assert rl.BUSINESS_DATA["delivery"]["text"] in out


def test_short_keyword_message_skips_ai(claude):
    reply = rl.generate_reply("what time do you open?")
    assert reply.source == "keyword" and not reply.notify_owner
    claude.messages.create.assert_not_called()


def test_long_keyword_message_goes_to_ai(claude):
    claude.messages.create.return_value = fake_response(
        {"action": "owner", "reply": "Thanks! I'll check with the owner and get back to you."})
    reply = rl.generate_reply("Can you make a birthday cake for Saturday for 12 people, and how much would it cost?")
    assert reply.source == "ai" and reply.notify_owner
    claude.messages.create.assert_called_once()


# ---- Claude path ----

def test_ai_answer(claude):
    claude.messages.create.return_value = fake_response({"action": "answer", "reply": "Hi there! 😊"})
    reply = rl.generate_reply("hi!")
    assert reply.text == "Hi there! 😊" and not reply.notify_owner


def test_ai_request_shape(claude):
    claude.messages.create.return_value = fake_response({"action": "answer", "reply": "hi"})
    rl.generate_reply("hello")
    kwargs = claude.messages.create.call_args.kwargs
    assert kwargs["model"] == rl.MODEL
    assert kwargs["output_config"]["format"]["type"] == "json_schema"
    assert "<customer_message>" in kwargs["messages"][0]["content"]
    assert "thinking" not in kwargs and "temperature" not in kwargs


@pytest.mark.parametrize("msg,lang", [("do you have parking", "en"), ("มีที่จอดรถไหม", "th")])
def test_ai_handoff_in_customer_language(claude, msg, lang):
    claude.messages.create.return_value = fake_response({"action": "handoff", "reply": ""})
    reply = rl.generate_reply(msg)
    assert reply.text == rl.HANDOFF_MESSAGE[lang] and reply.notify_owner


def test_invented_price_is_blocked(claude):
    claude.messages.create.return_value = fake_response(
        {"action": "answer", "reply": "A mocha is 85 THB!"})
    reply = rl.generate_reply("is there mocha?")
    assert reply.source == "handoff"


def test_real_price_allowed(claude):
    claude.messages.create.return_value = fake_response(
        {"action": "answer", "reply": "Yes, a latte is 75 บาท ค่ะ"})
    assert rl.generate_reply("ลาเต้มีไหมคะ").source == "ai"


@pytest.mark.parametrize("bad", ["not json", '{"reply": "x"}', "[]"])
def test_bad_ai_output_hands_off(claude, bad):
    claude.messages.create.return_value = fake_response(bad)
    assert rl.generate_reply("hello there friend").source == "handoff"


@pytest.mark.parametrize("stop", ["max_tokens", "refusal"])
def test_unfinished_ai_output_hands_off(claude, stop):
    claude.messages.create.return_value = fake_response({"action": "answer", "reply": "x"}, stop)
    assert rl.generate_reply("hello there friend").source == "handoff"


def test_ai_error_hands_off(claude):
    claude.messages.create.side_effect = RuntimeError("down")
    reply = rl.generate_reply("hello there friend")
    assert reply.source == "handoff" and reply.notify_owner


def test_ai_error_falls_back_to_keyword_answer(claude):
    claude.messages.create.side_effect = RuntimeError("down")
    msg = "Hi! I'm visiting Bangkok next week with my family, what time do you open on Sunday?"
    assert rl.generate_reply(msg).text == rl.BUSINESS_DATA["hours"]["text"]


def test_empty_message():
    assert rl.generate_reply("   ").source == "handoff"


def test_invents_price():
    assert not rl.invents_price("Latte 75 THB, croissant ฿55")
    assert rl.invents_price("Cake is 450 baht")
    assert rl.invents_price("฿999")
