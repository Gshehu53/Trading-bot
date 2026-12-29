"""Reads what Money bot says is ready to invest: unused Stocks plan money plus free money.

The nightly run needs MONEY_TOKEN in GitHub Actions secrets: a GitHub token that can only
READ the money-bot-data repository. It saves the figure to data/free_cash.json, which the
website shows. If the website also has MONEY_TOKEN in its own Secrets, it reads the live figure.
Without either, nothing is shown. This is arithmetic on your own budget, not financial advice.
"""
import html
import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

REPO = "Gshehu53/money-bot-data"
SAVED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "free_cash.json")


def read_cash(token: str | None) -> dict | None:
    """The live figure with a token, else the one saved last night. None if there is neither.
    Raises if Money bot cannot be read."""
    token = (token or "").strip()
    if not token:
        if not os.path.exists(SAVED):
            return None
        with open(SAVED, encoding="utf-8") as f:
            return _check(json.load(f))
    r = requests.get(f"https://api.github.com/repos/{REPO}/contents/free_cash.json", timeout=20,
                     headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github.raw+json"})
    r.raise_for_status()
    return _check(r.json())


def save_cash(c: dict | None):
    """Keeps the figure for the website. Called by the nightly run, which commits data/."""
    if c:
        os.makedirs(os.path.dirname(SAVED), exist_ok=True)
        with open(SAVED, "w", encoding="utf-8") as f:
            json.dump(c, f, indent=1)


def _check(c: dict) -> dict:
    # Money bot's month ends on the 24th: an older figure must not be shown as today's
    c["old"] = datetime.now(ZoneInfo("Africa/Lagos")).date().isoformat() > c["until"]
    return c


def details(c: dict) -> list[str]:
    out = []
    if c["stocks_unused"]:
        out.append(f"₦{c['stocks_unused']:,.0f} unused in your Stocks plan")
    if c["free"] > 0:
        out.append(f"₦{c['free']:,.0f} free after everything in your plan")
    elif c["free"] < 0:
        out.append(f"less ₦{-c['free']:,.0f}, because money received so far does not cover your whole plan")
    return out


def alert_lines(c: dict | None) -> list[str]:
    """Lines for the nightly alert. Quiet when there is nothing to invest."""
    if not c or c["old"] or not c["total"]:
        return []
    return [f"\n<b>💰 Ready to invest: ₦{c['total']:,.0f}</b>"] + [f"• {html.escape(d)}" for d in details(c)]
