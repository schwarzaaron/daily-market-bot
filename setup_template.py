"""Create (or check) the WhatsApp message template the bot sends.

Run once, locally:
    read -s WHATSAPP_TOKEN && export WHATSAPP_TOKEN     # paste the token, nothing is shown
    export WHATSAPP_WABA_ID=1234567890                  # WhatsApp Business Account ID
    python setup_template.py          # submit the template for review
    python setup_template.py status   # see if Meta approved it
"""

import os
import sys

import requests

from bot import GRAPH_VERSION, TEMPLATE_BODY, TEMPLATE_FOOTER, TEMPLATE_HEADER, TEMPLATE_NAME

NAME = os.environ.get("WHATSAPP_TEMPLATE", TEMPLATE_NAME)
URL = f"https://graph.facebook.com/{GRAPH_VERSION}/{os.environ['WHATSAPP_WABA_ID']}/message_templates"
AUTH = {"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}"}

EXAMPLE = [
    "S&P 500 7,297 -1.5% · Nasdaq 26,895 -2.6% · DAX 25,797 -0.5%",
    "Nvidia -7.8% · ASML -3.3% · TSMC -4.7% · Microsoft -3.7%",
    "10Y 5.02% -5bp · VIX 21.98 +1.4% · EUR/USD 1.0860 +0.4% · Oil 93.42 +2.0%",
    "$48,552 +10.7% (24h) · dominance 55%",
    "▲ SentinelOne +20%, DocuSign +15% · ▼ SiTime -70%, CoreWeave -12%",
    "Chip stocks fell after new export limits on AI chips were reported.",
    "Higher bond yields weigh on tech; oil rises on supply worries.",
    "US inflation data on Thursday could shift rate expectations.",
]

if sys.argv[1:] == ["status"]:
    r = requests.get(URL, headers=AUTH, params={"name": NAME, "fields": "name,status,category"}, timeout=30)
    print(r.status_code, r.json())
    sys.exit()

payload = {
    "name": NAME,
    "language": "en",
    "category": "UTILITY",
    "components": [
        {"type": "HEADER", "format": "TEXT", "text": TEMPLATE_HEADER, "example": {"header_text": ["Tue 08 Dec"]}},
        {"type": "BODY", "text": TEMPLATE_BODY, "example": {"body_text": [EXAMPLE]}},
        {"type": "FOOTER", "text": TEMPLATE_FOOTER},
    ],
}
r = requests.post(URL, headers=AUTH, json=payload, timeout=30)
print(r.status_code, r.json())
