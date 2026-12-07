"""Daily market brief to WhatsApp.

Collects prices (Yahoo), Bitcoin data (CoinGecko), news (Finnhub + RSS),
has Claude write a short brief and sends it as an approved WhatsApp template
through the Meta WhatsApp Cloud API.

Env: WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_TO, WHATSAPP_TEMPLATE (optional),
     ANTHROPIC_API_KEY, FINNHUB_KEY (optional)
Run: python bot.py            -> build and send
     python bot.py --dry-run  -> build and print only
"""

import datetime as dt
import os
import re
import sys
import time
from zoneinfo import ZoneInfo

import anthropic
import feedparser
import requests
import yfinance as yf

# ---------- what to watch ----------
WATCHLIST = {
    "Indices": {
        "^GSPC": "S&P 500",
        "^NDX": "Nasdaq",
        "^GDAXI": "DAX",
        "^STOXX50E": "Stoxx50",
    },
    "Tech": {
        "NVDA": "Nvidia",
        "ASML": "ASML",
        "TSM": "TSMC",
        "AVGO": "Broadcom",
        "AMD": "AMD",
        "MSFT": "Microsoft",
        "AAPL": "Apple",
        "GOOGL": "Alphabet",
        "AMZN": "Amazon",
        "META": "Meta",
    },
    "Macro": {
        "^TNX": "US 10Y %",
        "^VIX": "VIX",
        "EURUSD=X": "EUR/USD",
        "GC=F": "Gold",
        "BZ=F": "Oil",
    },
}
NEWS_SYMBOLS = ["NVDA", "ASML", "TSM", "MSFT", "GOOGL"]
RSS_FEEDS = {
    "Anthropic": "https://news.google.com/rss/search?q=Anthropic+AI+when:1d&hl=en-US&gl=US&ceid=US:en",
    "AI chips": "https://news.google.com/rss/search?q=AI+chips+stocks+when:1d&hl=en-US&gl=US&ceid=US:en",
    "Rates": "https://news.google.com/rss/search?q=Fed+OR+ECB+interest+rates+when:1d&hl=en-US&gl=US&ceid=US:en",
    "CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "Cointelegraph": "https://cointelegraph.com/rss/tag/bitcoin",
}
MIN_MOVER_CAP = 10e9  # only companies worth $10B+ count as "top movers"
TZ = ZoneInfo("Asia/Makassar")  # Bali
MODEL = "claude-opus-5-5"
GRAPH_VERSION = "v26.0"
HTTP = requests.Session()
HTTP.headers["User-Agent"] = "daily-market-bot/1.0"


def log(msg):
    print(msg, file=sys.stderr)


# ---------- data ----------
def get_prices():
    """{group: [(name, last, pct, date)]} from Yahoo daily closes."""
    tickers = [t for g in WATCHLIST.values() for t in g]
    closes = yf.download(tickers, period="10d", interval="1d", progress=False, auto_adjust=True)["Close"]
    out = {}
    for group, items in WATCHLIST.items():
        rows = []
        for t, name in items.items():
            s = closes[t].dropna() if t in closes else []
            if len(s) < 2:
                log(f"no data for {t}")
                continue
            last, prev = float(s.iloc[-1]), float(s.iloc[-2])
            rows.append((name, last, (last / prev - 1) * 100, s.index[-1].date()))
        out[group] = rows
    return out


def get_bitcoin():
    try:
        p = HTTP.get(
            "https://api.coingecko.com/api/v3/simple/price",
            params={"ids": "bitcoin", "vs_currencies": "usd", "include_24hr_change": "true"},
            timeout=20,
        ).json()["bitcoin"]
        g = HTTP.get("https://api.coingecko.com/api/v3/global", timeout=20).json()["data"]
        return {
            "price": p["usd"],
            "change_24h": p["usd_24h_change"],
            "dominance": g["market_cap_percentage"]["btc"],
        }
    except Exception as e:  # fall back to Yahoo
        log(f"coingecko failed: {e}")
        s = yf.download("BTC-USD", period="3d", interval="1d", progress=False, auto_adjust=True)["Close"].dropna()
        last, prev = float(s.iloc[-1].item()), float(s.iloc[-2].item())
        return {"price": last, "change_24h": (last / prev - 1) * 100, "dominance": None}


def get_movers():
    """Top 3 US gainers and losers among large companies."""
    out = {}
    for key in ("day_gainers", "day_losers"):
        try:
            quotes = yf.screen(key, count=50)["quotes"]
            big = [q for q in quotes if (q.get("marketCap") or 0) >= MIN_MOVER_CAP]
            out[key] = [
                (q["symbol"], q.get("shortName", q["symbol"]), q["regularMarketChangePercent"]) for q in big[:3]
            ]
        except Exception as e:
            log(f"movers {key} failed: {e}")
            out[key] = []
    return out


def get_finnhub_news():
    key = os.environ.get("FINNHUB_KEY")
    if not key:
        log("FINNHUB_KEY not set, skipping Finnhub")
        return []
    today = dt.date.today()
    since = (today - dt.timedelta(days=2)).isoformat()
    items = []
    try:
        general = HTTP.get(
            "https://finnhub.io/api/v1/news", params={"category": "general", "token": key}, timeout=20
        ).json()
        items += [("Market", n["headline"], n.get("summary", "")[:300]) for n in general[:15]]
        crypto = HTTP.get(
            "https://finnhub.io/api/v1/news", params={"category": "crypto", "token": key}, timeout=20
        ).json()
        items += [("Crypto", n["headline"], n.get("summary", "")[:300]) for n in crypto[:8]]
        for sym in NEWS_SYMBOLS:
            news = HTTP.get(
                "https://finnhub.io/api/v1/company-news",
                params={"symbol": sym, "from": since, "to": today.isoformat(), "token": key},
                timeout=20,
            ).json()
            items += [(sym, n["headline"], n.get("summary", "")[:300]) for n in news[:4]]
            time.sleep(0.3)
    except Exception as e:
        log(f"finnhub failed: {e}")
    return items


def get_rss_news():
    items = []
    for label, url in RSS_FEEDS.items():
        try:
            feed = feedparser.parse(HTTP.get(url, timeout=20).content)
            items += [(label, e.title, "") for e in feed.entries[:6]]
        except Exception as e:
            log(f"rss {label} failed: {e}")
    return items


# ---------- formatting ----------
def fmt_num(v):
    if v >= 1000:
        return f"{v:,.0f}"
    if v >= 10:
        return f"{v:,.2f}"
    return f"{v:,.4f}"


def short(name):
    name = re.sub(r",? (Inc\.?|Corp(oration)?\.?|Ltd\.?|plc|N\.V\.|Holdings?|Co\.?|Class [A-C])$", "", name.strip())
    return name if len(name) <= 14 else name.split()[0]


def one_line(text, limit):
    """WhatsApp template values may not contain newlines, tabs or 4+ spaces; cut at a word."""
    text = re.sub(r"\s+", " ", text or "").strip() or "-"
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0] + "…"


def price_vars(prices, btc, movers):
    """Five single-line values for the template: indices, tech, macro, bitcoin, movers."""

    def items(group, with_level):
        out = []
        for name, last, pct, _ in prices.get(group, []):
            if name == "US 10Y %":  # yield: level and change in basis points
                out.append(f"10Y {last:.2f}% {last * pct:+.0f}bp")
            elif with_level:
                out.append(f"{name} {fmt_num(last)} {pct:+.1f}%")
            else:
                out.append(f"{name} {pct:+.1f}%")
        return " · ".join(out) or "-"

    dom = f" · dominance {btc['dominance']:.0f}%" if btc.get("dominance") else ""
    up = [f"{short(n)} {p:+.0f}%" for _, n, p in movers.get("day_gainers", [])]
    down = [f"{short(n)} {p:+.0f}%" for _, n, p in movers.get("day_losers", [])]
    mv = " · ".join(filter(None, ["▲ " + ", ".join(up) if up else "", "▼ " + ", ".join(down) if down else ""]))
    return [
        items("Indices", True),
        items("Tech", False),
        items("Macro", True),
        f"${btc['price']:,.0f} {btc['change_24h']:+.1f}% (24h){dom}",
        mv or "-",
    ]


def last_close_date(prices):
    dates = [r[3] for r in prices.get("Indices", [])]
    return max(dates) if dates else None


# ---------- WhatsApp template ----------
# Must match the approved template exactly (see setup_template.py).
TEMPLATE_HEADER = "Market brief {{1}}"
TEMPLATE_BODY = (
    "*Indices:* {{1}}\n\n"
    "*Tech:* {{2}}\n\n"
    "*Macro:* {{3}}\n\n"
    "*Bitcoin:* {{4}}\n\n"
    "*Top US movers:* {{5}}\n\n"
    "*What happened:* {{6}}\n\n"
    "*What's moving markets:* {{7}}\n\n"
    "*Watch next:* {{8}}\n\n"
    "Prices are from the last close; the summary is written by Claude."
)
TEMPLATE_FOOTER = "Info only, not investment advice."
BODY_LIMIT = 1024


def render(template, values):
    for i, v in enumerate(values, 1):
        template = template.replace("{{%d}}" % i, v)
    return template


# ---------- Claude ----------
SYSTEM = """You write a short daily market brief that is sent to one person by WhatsApp.
The reader follows tech stocks (especially Nvidia, ASML and AI chips), Anthropic, Bitcoin,
and the broad market (S&P 500, Nasdaq, DAX, oil, interest rates).

Reply with exactly three lines and nothing else:
HAPPENED: the biggest moves of the last session and the reason behind them.
MOVING: the stories and narratives driving sentiment right now (e.g. rate expectations, AI spending,
chip export rules, oil supply, crypto fears such as quantum computing risks to Bitcoin) and in which
direction they push prices.
WATCH: dated upcoming events (Fed/ECB meetings, CPI, big earnings) and why they matter.

Rules:
- Each line at most {limit} characters, plain sentences, no line breaks, no links, no markdown.
- Information only. Never give buy/sell/hold advice, price targets or tell the reader what to do with money.
  Describe how events tend to affect markets in neutral terms ("could weigh on chip stocks").
- Only state facts you found in the provided data or in web search results; skip anything you cannot back up.
- Use web search to check what is driving markets today and to fill gaps (keep it to a few searches)."""


def write_brief(prices_text, news, today, close_date, limit):
    news_text = "\n".join(f"[{src}] {title}" + (f" - {summ}" if summ else "") for src, title, summ in news)
    close = f"{close_date:%A %d %B}" if close_date else "unknown"
    user = (
        f"Today is {today:%A %d %B %Y} (Bali time). Stock prices are the last close ({close}).\n\n"
        f"PRICES\n{prices_text}\n\nHEADLINES\n{news_text or '(none)'}"
    )
    client = anthropic.Anthropic()
    messages = [{"role": "user", "content": user}]
    for _ in range(5):  # resume the server-side web search loop on pause_turn
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM.replace("{limit}", str(limit)),
            messages=messages,
            output_config={"effort": "medium"},
            tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": 5}],
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if resp.stop_reason != "pause_turn":
            break
        messages = [messages[0], {"role": "assistant", "content": resp.content}]
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"Claude declined: {resp.stop_details}")
    text = "".join(b.text for b in resp.content if b.type == "text")
    parts = {}
    for key in ("HAPPENED", "MOVING", "WATCH"):
        m = re.search(rf"{key}:\s*(.+?)(?=\n\s*(?:HAPPENED|MOVING|WATCH):|\Z)", text, re.S)
        parts[key] = m.group(1).strip() if m else ""
    return [parts["HAPPENED"], parts["MOVING"], parts["WATCH"]]


def send_whatsapp(header_value, body_values):
    """Send the approved template via the Meta WhatsApp Cloud API."""
    phone_id = os.environ["WHATSAPP_PHONE_NUMBER_ID"]
    r = HTTP.post(
        f"https://graph.facebook.com/{GRAPH_VERSION}/{phone_id}/messages",
        headers={"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}"},
        json={
            "messaging_product": "whatsapp",
            "to": re.sub(r"\D", "", os.environ["WHATSAPP_TO"]),
            "type": "template",
            "template": {
                "name": os.environ.get("WHATSAPP_TEMPLATE", "daily_market_brief"),
                "language": {"code": "en"},
                "components": [
                    {"type": "header", "parameters": [{"type": "text", "text": header_value}]},
                    {"type": "body", "parameters": [{"type": "text", "text": v} for v in body_values]},
                ],
            },
        },
        timeout=60,
    )
    if r.status_code != 200:
        raise RuntimeError(f"WhatsApp send failed ({r.status_code}): {r.text[:500]}")
    log(f"sent: {r.json().get('messages', [{}])[0].get('id')}")


def main():
    dry = "--dry-run" in sys.argv
    today = dt.datetime.now(TZ)
    prices = get_prices()
    btc = get_bitcoin()
    movers = get_movers()
    close_date = last_close_date(prices)
    news = get_finnhub_news() + get_rss_news()

    price_values = [one_line(v, 200) for v in price_vars(prices, btc, movers)]
    static_len = len(render(TEMPLATE_BODY, [""] * 8))
    room = BODY_LIMIT - 10 - static_len - sum(len(v) for v in price_values)
    per_line = max(60, room // 3)

    try:
        brief = write_brief("\n".join(price_values), news, today, close_date, per_line - 10)
    except Exception as e:
        log(f"brief failed, sending numbers only: {e}")
        brief = ["(summary unavailable today)"] * 3
    body_values = price_values + [one_line(b, per_line) for b in brief]
    header_value = f"{today:%a %d %b}"

    preview = "\n\n".join(
        [render(TEMPLATE_HEADER, [header_value]), render(TEMPLATE_BODY, body_values), TEMPLATE_FOOTER]
    )
    print(preview)
    body_len = len(render(TEMPLATE_BODY, body_values))
    log(f"\n(body {body_len}/{BODY_LIMIT} chars, {len(news)} headlines)")
    if body_len > BODY_LIMIT:
        raise RuntimeError("body too long for the template")
    if not dry:
        send_whatsapp(header_value, body_values)


if __name__ == "__main__":
    main()
