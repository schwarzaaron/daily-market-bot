"""Create (or check) the two WhatsApp message templates the bot sends.

Run locally:
    read -s WHATSAPP_TOKEN && export WHATSAPP_TOKEN     # paste the token, nothing is shown
    export WHATSAPP_WABA_ID=1234567890                  # WhatsApp Business Account ID
    python setup_template.py          # submit both templates for review
    python setup_template.py status   # see if Meta approved them
"""

import os
import sys

import requests

from bot import FOOTER, GRAPH_VERSION, TEMPLATES

URL = f"https://graph.facebook.com/{GRAPH_VERSION}/{os.environ['WHATSAPP_WABA_ID']}/message_templates"
AUTH = {"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}"}

EXAMPLES = {
    "numbers": [
        "S&P 500 7,297 -1.5% · Nasdaq 26,895 -2.6% · DAX 25,797 -0.5%",
        "10Y 5.02% -5bp · VIX 21.98 +1.4% · EUR/USD 1.0860 +0.4% · Oil 93.42 +2.0%",
        "Nvidia -7.8% · ASML -3.3% · TSMC -4.7% · Microsoft -3.7%",
        "$48,552 +10.7% (24h) · dominance 55%",
        "▲ SentinelOne +20%, DocuSign +15% · ▼ SiTime -70%, CoreWeave -12%",
    ],
    "analysis": [
        "Stocks fell as higher bond yields made richly valued tech shares look expensive.",
        "Investors still expect strong AI chip demand but question how fast big cloud spending pays off.",
        "Inflation came in hotter than expected last week, pushing back hopes for rate cuts.",
        "Cooler inflation or a softer Fed tone could ease pressure on yields and lift tech again.",
        "US inflation data on Thursday and Broadcom earnings next week are the key events.",
    ],
}

if sys.argv[1:] == ["status"]:
    for t in TEMPLATES.values():
        r = requests.get(URL, headers=AUTH, params={"name": t["name"], "fields": "name,status,category"}, timeout=30)
        print(r.status_code, r.json().get("data", r.json()))
    sys.exit()

for key, t in TEMPLATES.items():
    payload = {
        "name": t["name"],
        "language": "en",
        "category": "UTILITY",
        "components": [
            {"type": "HEADER", "format": "TEXT", "text": t["header"], "example": {"header_text": ["Tue 08 Dec"]}},
            {"type": "BODY", "text": t["body"], "example": {"body_text": [EXAMPLES[key]]}},
            {"type": "FOOTER", "text": FOOTER},
        ],
    }
    r = requests.post(URL, headers=AUTH, json=payload, timeout=30)
    print(t["name"], r.status_code, r.json())
