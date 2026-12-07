# Daily market brief → WhatsApp

A small personal bot: every morning at ~9:00 Bali time it sends one WhatsApp message with

- 📈 indices (S&P 500, Nasdaq 100, DAX, Euro Stoxx 50)
- 💻 big tech & AI chips (Nvidia, ASML, TSMC, Broadcom, AMD, Microsoft, Apple, Alphabet, Amazon, Meta)
- 🌍 macro (US 10Y yield, VIX, EUR/USD, gold, Brent oil)
- ₿ Bitcoin
- 🚀 top US movers ($10B+ companies)
- 🧠 a short AI-written brief (OpenAI): what happened, what's moving markets, what to watch next

**Information only, not investment advice.**

## How it works

```
GitHub Actions (cron, daily)
  ├─ Yahoo Finance (yfinance) … prices
  ├─ CoinGecko ……………………… Bitcoin
  ├─ Finnhub ……………………………… market + company news
  ├─ RSS (Google News, CoinDesk, Cointelegraph) … headlines
  ├─ OpenAI (+ web search) …… short brief
  └─ Meta WhatsApp Cloud API … WhatsApp (approved message template)
```

Edit `WATCHLIST`, `NEWS_SYMBOLS` and `RSS_FEEDS` at the top of `bot.py` to change what it covers.
Change the time in `.github/workflows/daily.yml` (cron is in UTC).

## Moving to another time zone

1. In `bot.py`, change `TIMEZONE` (e.g. `"Europe/Berlin"`) and `PLACE` (e.g. `"Berlin"`) at the top.
2. In `.github/workflows/daily.yml`, set the cron in **UTC**: 9:00 local − UTC offset − 20 min head start.
   Example Berlin: winter (UTC+1) → `40 7 * * *`, summer (UTC+2) → `40 6 * * *`.
3. In Europe the cron has to change again at the summer/winter time switch (GitHub cron knows only UTC).

Easiest: tell Claude "I'm in Berlin now" and it makes these changes.

## Setup

1. **WhatsApp (Meta Cloud API)**: create a Meta developer app with the WhatsApp product. Its free
   test number can message up to 5 verified numbers; add yours as a recipient.
   Create a permanent token (Business settings → System users → Generate token with
   `whatsapp_business_messaging` + `whatsapp_business_management`, expiry *Never*).
2. **Template**: business-initiated messages need an approved template. Create it once with
   `python setup_template.py` (see the top of that file), then check `python setup_template.py status`.
3. **Finnhub**: free API key at https://finnhub.io (optional; without it the bot uses RSS only).
4. **OpenAI**: API key at https://platform.openai.com (roughly $1–5 a month).
5. Add the repo secrets (Settings → Secrets and variables → Actions, or `gh secret set NAME`):
   `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_TO` (your number with country code),
   `OPENAI_API_KEY`, `FINNHUB_KEY` (optional: `OPENAI_MODEL`).
6. Actions tab → *Daily market brief* → **Run workflow** to send a test.

**Cost**: free on Meta's test number. On a real business number Meta charges per template message,
by category and recipient country (a few cents each).

## Run locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python bot.py --dry-run   # prints the message, sends nothing
```

Set the same variables in your shell to send for real.
