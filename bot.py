"""Daily market brief to WhatsApp.

Collects prices (Yahoo), Bitcoin data (CoinGecko), news (Finnhub + RSS),
has an OpenAI model write a short market analysis and sends both as two approved
WhatsApp templates (numbers first, then the analysis) through the Meta WhatsApp Cloud API.

Env: WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_TO,
     OPENAI_API_KEY, OPENAI_MODEL (optional), FINNHUB_KEY (optional)
Run: python bot.py            -> build and send
     python bot.py --dry-run  -> build and print only
"""

import datetime as dt
import os
import re
import sys
import time
from zoneinfo import ZoneInfo

import feedparser
import requests
import yfinance as yf
from openai import OpenAI

# ---------- where you are (change these two when you move; also the cron in .github/workflows/daily.yml) ----------
TIMEZONE = "Asia/Makassar"
PLACE = "Bali"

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
TZ = ZoneInfo(TIMEZONE)
MODEL = "gpt-6.2-sol"  # OpenAI model; override with OPENAI_MODEL
GRAPH_VERSION = "v26.0"
HTTP = requests.Session()
HTTP.headers["User-Agent"] = "daily-market-bot/1.0"


def log(msg):
    print(msg, file=sys.stderr)


# ---------- data ----------
def get_prices():
    """{group: [(name, last, pct, date)]} from Yahoo daily closes."""
    tickers = [t for g in WATCHLIST.values() for t in g]
    closes = yf.download(tickers, period="10d", interval="1d", progress=False, auto_adjust=True, threads=False)["Close"]
    out = {}
    for group, items in WATCHLIST.items():
        rows = []
        for t, name in items.items():
            s = closes[t].dropna() if t in closes else []
            if len(s) < 2:  # retry one ticker on its own (Yahoo sometimes drops one in a batch)
                time.sleep(1)
                s = yf.Ticker(t).history(period="10d", interval="1d", auto_adjust=True)["Close"].dropna()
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


def fit(text, limit):
    """Shorten to whole sentences when possible, else cut at a word."""
    text = one_line(text, 10_000)
    if len(text) <= limit:
        return text
    out = ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if len(out) + len(sentence) + 1 > limit:
            break
        out = f"{out} {sentence}".strip()
    return out or one_line(text, limit)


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


# ---------- WhatsApp templates ----------
# Each must match its approved template exactly (see setup_template.py).
FOOTER = "Info only, not investment advice."
BODY_LIMIT = 1024
TEMPLATES = {
    "numbers": {
        "name": "market_numbers_daily",
        "header": "Markets {{1}}",
        "body": (
            "📈 *Indices:* {{1}}\n\n"
            "🌍 *Macro:* {{2}}\n\n"
            "💻 *Tech & AI:* {{3}}\n\n"
            "₿ *Bitcoin:* {{4}}\n\n"
            "🚀 *Top US movers:* {{5}}\n\n"
            "Prices are from the last close. The analysis follows in the next message."
        ),
    },
    "analysis": {
        "name": "market_analysis_daily",
        "header": "Market analysis {{1}}",
        "body": (
            "🧭 *Why markets move:* {{1}}\n\n"
            "🤖 *Mood on AI:* {{2}}\n\n"
            "🔄 *What changed lately:* {{3}}\n\n"
            "⚠️ *What could turn it:* {{4}}\n\n"
            "🔭 *Outlook:* {{5}}\n\n"
            "AI-written from today's news and web search."
        ),
    },
}
# Fallback while the pair above waits for Meta's approval: the older, already active
# single-message template (8 values: 5 number lines + 3 short analysis lines).
OLD_TEMPLATE = {
    "name": "market_brief_daily",
    "header": "Market brief {{1}}",
    "body": (
        "*Indices:* {{1}}\n\n"
        "*Tech:* {{2}}\n\n"
        "*Macro:* {{3}}\n\n"
        "*Bitcoin:* {{4}}\n\n"
        "*Top US movers:* {{5}}\n\n"
        "*What happened:* {{6}}\n\n"
        "*What's moving markets:* {{7}}\n\n"
        "*Watch next:* {{8}}\n\n"
        "Prices are from the last close; the summary is AI-written."
    ),
}


class TemplateNotReady(Exception):
    """Meta says the template doesn't exist (yet) for this language, e.g. still in review."""


def render(template, values):
    for i, v in enumerate(values, 1):
        template = template.replace("{{%d}}" % i, v)
    return template


def room_per_value(body, fixed_values, n_free):
    """Characters left for each free value so the rendered body stays under the limit."""
    used = len(render(body, fixed_values + [""] * n_free))
    return (BODY_LIMIT - 15 - used) // n_free


# ---------- AI analysis ----------
ANALYSIS_KEYS = ("WHY", "AI", "CHANGED", "TURN", "OUTLOOK")
SYSTEM = """You are a market analyst writing a short daily analysis for one person, sent by WhatsApp.
The reader follows the broad market (S&P 500, Nasdaq, DAX, rates, oil), tech and AI stocks
(Nvidia, ASML, TSMC, Broadcom, AMD, the big platforms, Anthropic) and Bitcoin.
They want analysis, not a list of what went up or down: reasons, context, and what it means.

Reply with exactly five lines and nothing else:
WHY: why markets are moving the way they are right now: the main drivers and the reasoning behind them (no price list).
AI: the mood on AI: hype vs. doubts, capex plans, chip demand, valuations, notable views from investors or companies.
CHANGED: what changed over the last days and weeks (economic data, Fed/ECB, earnings, policy, news) and how that shifted the picture.
TURN: what would have to happen for the current direction to turn, and which signs to look for.
OUTLOOK: what to watch next, with dates (data releases, central bank meetings, big earnings) and why each matters.

Rules:
- Each line 2 sentences, at most {limit} characters, in English, plain text, no line breaks, no links, no source names in brackets, no markdown.
- Ground everything in the provided data, headlines and your web search of today's news. Give reasons.
  Never invent facts, numbers, quotes or dates; if you can't back something up, leave it out.
- Information only. Never give buy/sell/hold advice, price targets or tell the reader what to do with money.
  Describe effects neutrally ("could weigh on chip stocks").
- Use web search to check what is driving markets today and what analysts are saying (a few searches)."""


def strip_citations(text):
    """Drop the source links web search adds, e.g. ([reuters.com](https://...)), so they don't eat the length."""
    text = re.sub(r"\(?\[[^\]]*\]\([^)]*\)\)?", "", text)
    text = re.sub(r"https?://\S+", "", text)
    return re.sub(r"[ \t]+([.,;:])", r"\1", text)


def write_analysis(prices_text, news, today, close_date, limit):
    news_text = "\n".join(f"[{src}] {title}" + (f" - {summ}" if summ else "") for src, title, summ in news)
    close = f"{close_date:%A %d %B}" if close_date else "unknown"
    user = (
        f"Today is {today:%A %d %B %Y} ({PLACE} time). Stock prices are the last close ({close}).\n\n"
        f"PRICES\n{prices_text}\n\nHEADLINES\n{news_text or '(none)'}"
    )
    resp = OpenAI().responses.create(
        model=os.environ.get("OPENAI_MODEL", MODEL),
        instructions=SYSTEM.replace("{limit}", str(limit)),
        input=user,
        tools=[{"type": "web_search"}],
        reasoning={"effort": "medium"},
    )
    text = strip_citations(resp.output_text or "")
    keys = "|".join(ANALYSIS_KEYS)
    parts = []
    for key in ANALYSIS_KEYS:
        m = re.search(rf"(?:^|\n)\s*{key}:\s*(.+?)(?=\n\s*(?:{keys}):|\Z)", text, re.S)
        parts.append(m.group(1).strip() if m else "")
    if not any(parts):
        raise RuntimeError(f"analysis not in the expected format: {text[:300]}")
    return parts


def send_whatsapp(template, header_value, body_values):
    """Send one approved template via the Meta WhatsApp Cloud API."""
    phone_id = os.environ["WHATSAPP_PHONE_NUMBER_ID"]
    r = HTTP.post(
        f"https://graph.facebook.com/{GRAPH_VERSION}/{phone_id}/messages",
        headers={"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}"},
        json={
            "messaging_product": "whatsapp",
            "to": re.sub(r"\D", "", os.environ["WHATSAPP_TO"]),
            "type": "template",
            "template": {
                "name": template["name"],
                "language": {"code": "en"},
                "components": [
                    {"type": "header", "parameters": [{"type": "text", "text": header_value}]},
                    {"type": "body", "parameters": [{"type": "text", "text": v} for v in body_values]},
                ],
            },
        },
        timeout=60,
    )
    if r.status_code != 200 and '"code":132001' in r.text.replace(" ", ""):
        raise TemplateNotReady(template["name"])
    if r.status_code != 200:
        raise RuntimeError(f"WhatsApp send failed ({template['name']}, {r.status_code}): {r.text[:500]}")
    log(f"sent {template['name']}: {r.json().get('messages', [{}])[0].get('id')}")


def diagnose():
    """Send 3 test messages to see which kind gets through: free text, hello_world, the market template."""
    phone_id = os.environ["WHATSAPP_PHONE_NUMBER_ID"]
    to = re.sub(r"\D", "", os.environ["WHATSAPP_TO"])
    tests = [
        ("1 free text (needs your 'hi' in the last 24 h)", {"type": "text", "text": {"body": "Test 1/3: plain text from the market bot"}}),
        ("2 hello_world (Meta sample, utility)", {"type": "template", "template": {"name": "hello_world", "language": {"code": "en_US"}}}),
    ]
    for label, msg in tests:
        r = HTTP.post(
            f"https://graph.facebook.com/{GRAPH_VERSION}/{phone_id}/messages",
            headers={"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}"},
            json={"messaging_product": "whatsapp", "to": to, **msg},
            timeout=60,
        )
        log(f"{label}: {r.status_code} {r.text[:300]}")
        time.sleep(3)
    today = dt.datetime.now(TZ)
    values = ["Test 3/3"] + ["-"] * 7
    try:
        send_whatsapp(OLD_TEMPLATE, f"{today:%a %d %b}", values)
        log("3 market template (marketing): accepted")
    except Exception as e:
        log(f"3 market template (marketing): {e}")


def preview(template, header_value, body_values):
    body = render(template["body"], body_values)
    print(f"===== {template['name']} ({len(body)}/{BODY_LIMIT} chars) =====")
    print(render(template["header"], [header_value]) + "\n\n" + body + "\n\n" + FOOTER + "\n")
    if len(body) > BODY_LIMIT:
        raise RuntimeError(f"{template['name']} body too long")


def main():
    if "--diagnose" in sys.argv:
        return diagnose()
    dry = "--dry-run" in sys.argv
    today = dt.datetime.now(TZ)
    prices = get_prices()
    btc = get_bitcoin()
    movers = get_movers()
    close_date = last_close_date(prices)
    news = get_finnhub_news() + get_rss_news()
    header_value = f"{today:%a %d %b}"
    log(f"{len(news)} headlines")

    # 1) numbers: indices, macro, tech & AI, bitcoin, movers
    indices, tech, macro, bitcoin, movers_line = price_vars(prices, btc, movers)
    numbers = [one_line(v, 220) for v in (indices, macro, tech, bitcoin, movers_line)]
    preview(TEMPLATES["numbers"], header_value, numbers)

    # 2) analysis: five parts, each sized to fit the body
    limit = room_per_value(TEMPLATES["analysis"]["body"], [], 5)
    analysis_error = None
    try:
        parts = write_analysis("\n".join(numbers), news, today, close_date, limit - 15)
        analysis = [one_line(p or "-", limit) for p in parts]
        preview(TEMPLATES["analysis"], header_value, analysis)
    except Exception as e:
        analysis, analysis_error = None, e
        log(f"analysis failed, sending numbers only: {e}")

    # fallback values for the old single template: numbers in its order + 3 condensed analysis lines
    old_numbers = [one_line(v, 220) for v in (indices, tech, macro, bitcoin, movers_line)]
    old_limit = room_per_value(OLD_TEMPLATE["body"], old_numbers, 3)
    old_text = [fit(analysis[i], old_limit) for i in (0, 1, 4)] if analysis else ["(analysis unavailable today)"] * 3
    old_values = old_numbers + old_text

    if dry:
        preview(OLD_TEMPLATE, header_value, old_values)
    else:
        try:
            send_whatsapp(TEMPLATES["numbers"], header_value, numbers)
            if analysis:
                time.sleep(3)  # keep the order: numbers first
                send_whatsapp(TEMPLATES["analysis"], header_value, analysis)
            log("path: new two-message templates")
        except TemplateNotReady as e:
            log(f"path: fallback to {OLD_TEMPLATE['name']} ({e} not approved yet)")
            preview(OLD_TEMPLATE, header_value, old_values)
            send_whatsapp(OLD_TEMPLATE, header_value, old_values)
    if analysis_error:
        raise SystemExit(f"analysis failed: {analysis_error}")


if __name__ == "__main__":
    main()
