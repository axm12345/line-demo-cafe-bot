# LINE auto-reply bot for small businesses

**A LINE chatbot that answers a shop's customers instantly, in Thai or English, and hands the chat to a real person when it isn't sure.**

Small shops in Thailand get most customer questions on LINE: *"what time do you open?"*, *"how much is a latte?"*, *"do you deliver?"*. When the owner is busy, those messages sit unanswered and customers go elsewhere. This bot replies straight away, using only the shop's real information.

This version is set up for a demo café. Swap one file and it becomes any shop's bot.

## What a chat looks like

<img src="docs/chat-example.png" width="340" alt="Customer asks opening hours, price in Thai and delivery; the bot answers each instantly">

<sub>The replies are the bot's real output from running its code. The chat window is recreated in LINE's style for this picture.</sub>

More examples, including when Claude steps in:

| Customer types | Bot replies | How it decided |
|---|---|---|
| what time do you open? | We're open every day from 8:00 AM to 8:00 PM, including weekends and public holidays. | Keyword match ("open"): instant and free |
| ราคาเท่าไหร่ *(how much?)* | เมนูของร้าน: เอสเพรสโซ่ 60 บาท, ลาเต้ 75 บาท… *(the menu, in Thai)* | Thai keyword match ("ราคา"), answered in Thai |
| do you deliver to Silom? | We deliver within a 3km radius via Grab/LINE MAN… | Keyword match ("deliver") |
| hi, thanks so much! | A short, friendly reply in the customer's language | No keyword, so Claude writes it |
| can you make a birthday cake for Saturday? | Says thanks, and that they'll check with the owner and follow up | Claude **doesn't make up an answer**, and the owner gets a LINE alert |
| do you have parking? | That's a great question! Let me check with the team and get back to you shortly 🙏 | Claude isn't sure, so it **hands off to a human** and alerts the owner |

<sub>Keyword replies come word for word from the shop's info (shortened here). Claude writes its replies fresh each time, so the wording varies.</sub>

## How it decides what to say

```
customer message
   │
   ├─ 1. Short, and matches a keyword (English or Thai)?  ──►  send the shop's stored answer, in their language
   │
   ├─ 2. Otherwise ask Claude, giving it ONLY the shop's info  ──►  natural reply
   │
   └─ 3. Claude would have to guess, or it's a custom request?  ──►  tell the customer a person will follow up,
                                                                    and alert the owner on LINE
```

- **Keywords first.** Short questions about hours, menu, delivery and location get an exact answer from `business_data.json`, in Thai or English. That's fast, free, and always correct.
- **AI for everything else.** Claude replies in the customer's language, keeps it short, and is told never to invent prices, hours or policies. A reply that quotes a price not in the shop's info is blocked and handed off.
- **Honest hand-off.** If the answer isn't in the shop's info, the customer hears that a person will follow up, and the owner gets a LINE alert with the customer's name and message.

## Reliability

- The webhook answers LINE immediately and does the slow work in the background, so LINE never times out.
- Repeated deliveries of the same event are answered once.
- If the reply token has expired (for example after the server wakes up), the answer is sent as a push message instead.
- LINE's typing dots show while Claude is thinking.

## Make it any shop's bot

1. Put the shop's real hours, menu, delivery zone and location in `business_data.json` (`text` in English, `text_th` in Thai).
2. Add the ways their customers actually ask things to `KEYWORD_MAP` in `reply_logic.py`.

That's it. The rest of the code stays the same.

## Tech

Python · Flask · LINE Messaging API (line-bot-sdk v3) · Claude API

## Run it yourself

```bash
pip install -r requirements.txt
export LINE_CHANNEL_SECRET=...        # from the LINE Developers Console
export LINE_CHANNEL_ACCESS_TOKEN=...
export ANTHROPIC_API_KEY=...
export OWNER_USER_ID=...              # optional: owner's LINE user ID, for alerts
python app.py
```

Expose it with `ngrok http 5000` and set `https://<your-ngrok-url>/callback` as the webhook in the LINE Developers Console.

### Deploying on Render

- Start command: `gunicorn app:app --workers 1 --threads 4 --timeout 60`
- Environment variables: the four above. `ANTHROPIC_MODEL` is optional (default `claude-sonnet-5-5`).
- The free plan sleeps after 15 minutes without traffic. Point a free uptime pinger (for example cron-job.org or UptimeRobot) at `https://<your-app>.onrender.com/` every 10 minutes to keep it awake, and turn on **Webhook redelivery** in the LINE Developers Console so messages sent while it wakes up are retried.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```
