"""
LINE webhook server.

Receives messages from LINE, asks reply_logic.py what to say, and sends the
reply back. All of the bot's behaviour lives in reply_logic.py.

The webhook answers LINE straight away and does the slow work (Claude, LINE
API calls) on a background thread, so LINE never times out waiting for us.
"""

import logging
import os
import sys
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from flask import Flask, abort, request
from linebot.v3 import WebhookParser
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.messaging import (
    ApiClient,
    Configuration,
    MessagingApi,
    PushMessageRequest,
    ReplyMessageRequest,
    ShowLoadingAnimationRequest,
    TextMessage,
)
from linebot.v3.webhooks import (
    MessageEvent,
    StickerMessageContent,
    TextMessageContent,
    UserSource,
)

from reply_logic import Reply, generate_reply

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("bot")

# Credentials from the LINE Developers Console, read from environment
# variables so they never appear in the code.
_missing = [v for v in ("LINE_CHANNEL_SECRET", "LINE_CHANNEL_ACCESS_TOKEN", "ANTHROPIC_API_KEY")
            if not os.environ.get(v)]
if _missing:
    raise RuntimeError("Missing environment variables: " + ", ".join(_missing))

CHANNEL_SECRET = os.environ["LINE_CHANNEL_SECRET"]
CHANNEL_ACCESS_TOKEN = os.environ["LINE_CHANNEL_ACCESS_TOKEN"]
# Optional: the owner's LINE user ID (LINE Developers Console > Basic settings
# > "Your user ID"). When set, the owner gets a LINE message whenever a
# customer needs a person. The owner must have added the bot as a friend.
OWNER_USER_ID = os.environ.get("OWNER_USER_ID", "").strip()

configuration = Configuration(access_token=CHANNEL_ACCESS_TOKEN)
parser = WebhookParser(CHANNEL_SECRET)
executor = ThreadPoolExecutor(max_workers=4)

LINE_TEXT_LIMIT = 5000  # LINE rejects text messages longer than this.

# Sent for photos, voice messages, files and so on. The bot can't tell the
# customer's language from those, so it answers in both.
NON_TEXT_REPLY = (
    "ขอบคุณที่ส่งข้อความมานะคะ ทางร้านจะเช็กและตอบกลับโดยเร็วค่ะ 🙏\n"
    "Thanks for your message! The team will take a look and get back to you soon 🙏"
)

app = Flask(__name__)


# ------------------------------------------------------------ dedupe ---

class _SeenEvents:
    """Remembers recent webhook event IDs so a redelivered event is handled once."""

    def __init__(self, size: int = 2000):
        self._ids: OrderedDict[str, None] = OrderedDict()
        self._size = size
        self._lock = threading.Lock()

    def first_time(self, event_id: str | None) -> bool:
        if not event_id:
            return True
        with self._lock:
            if event_id in self._ids:
                return False
            self._ids[event_id] = None
            if len(self._ids) > self._size:
                self._ids.popitem(last=False)
            return True


seen_events = _SeenEvents()


# ------------------------------------------------------------ routes ---

@app.route("/callback", methods=["POST"])
def callback():
    """Webhook endpoint registered in the LINE Developers Console."""
    signature = request.headers.get("X-Line-Signature", "")
    body = request.get_data(as_text=True)

    try:
        events = parser.parse(body, signature)
    except InvalidSignatureError:
        # The request wasn't signed by LINE, so reject it.
        logger.warning("Rejected webhook with an invalid signature")
        abort(400)
    except Exception:
        logger.exception("Could not parse webhook body")
        abort(400)

    for event in events:
        if isinstance(event, MessageEvent) and seen_events.first_time(event.webhook_event_id):
            executor.submit(_safe_handle, event)

    return "OK"


@app.route("/", methods=["GET"])
def health_check():
    """Health check, also the URL for an uptime pinger to keep the server awake."""
    return "Bot is running!"


# ---------------------------------------------------------- handling ---

def _safe_handle(event: MessageEvent) -> None:
    try:
        handle_message(event)
    except Exception:
        logger.exception("Failed to handle event %s", event.webhook_event_id)


def handle_message(event: MessageEvent) -> None:
    user_id = event.source.user_id if isinstance(event.source, UserSource) else None

    with ApiClient(configuration) as api_client:
        api = MessagingApi(api_client)

        if isinstance(event.message, TextMessageContent):
            customer_text = event.message.text
            if user_id:
                _show_typing(api, user_id)
            reply = generate_reply(customer_text)
        elif isinstance(event.message, StickerMessageContent):
            return  # A sticker on its own needs no answer.
        else:
            customer_text = f"[{event.message.type} message]"
            reply = Reply(NON_TEXT_REPLY, notify_owner=True, source="handoff")

        logger.info("Reply (%s, owner=%s) to %s", reply.source, reply.notify_owner, user_id)
        send_to_customer(api, event, user_id, reply.text)

        if reply.notify_owner and user_id != OWNER_USER_ID:
            notify_owner(api, user_id, customer_text, reply.text)


def _show_typing(api: MessagingApi, user_id: str) -> None:
    """Show LINE's loading dots while Claude thinks (one-to-one chats only)."""
    try:
        api.show_loading_animation(ShowLoadingAnimationRequest(chat_id=user_id, loading_seconds=20))
    except Exception:
        logger.debug("Loading animation failed", exc_info=True)


def send_to_customer(api: MessagingApi, event: MessageEvent, user_id: str | None, text: str) -> None:
    """
    Reply with the reply token (free). If the token has expired, for example
    because the event was redelivered after the server woke up, fall back to a
    push message (counts toward the monthly message quota).
    """
    messages = [TextMessage(text=text[:LINE_TEXT_LIMIT])]
    try:
        api.reply_message(ReplyMessageRequest(reply_token=event.reply_token, messages=messages))
        return
    except Exception as exc:
        if not user_id:
            raise
        logger.warning("Reply failed (%s); sending as a push message instead", exc)
    api.push_message(PushMessageRequest(to=user_id, messages=messages))


def notify_owner(api: MessagingApi, user_id: str | None, customer_text: str, bot_reply: str) -> None:
    """Tell the owner on LINE that a customer is waiting for a person."""
    if not OWNER_USER_ID:
        logger.info("A customer needs a person, but OWNER_USER_ID is not set")
        return

    name = "A customer"
    if user_id:
        try:
            name = api.get_profile(user_id).display_name
        except Exception:
            logger.debug("Could not fetch profile", exc_info=True)

    alert = (
        f"🔔 {name} needs a reply\n\n"
        f"They wrote:\n{customer_text[:1500]}\n\n"
        f"Bot told them:\n{bot_reply[:1000]}\n\n"
        "Reply to them in the LINE OA Manager chat."
    )
    try:
        api.push_message(PushMessageRequest(to=OWNER_USER_ID, messages=[TextMessage(text=alert)]))
    except Exception:
        logger.exception("Could not alert the owner")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, threaded=True)
