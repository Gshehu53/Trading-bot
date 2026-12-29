"""Daily alert: updates NGX prices, runs the screener, values your portfolio,
builds the dashboard and sends a summary (plus the dashboard file) to Telegram
and/or email.

    python daily_alert.py              # full run, sends alerts
    python daily_alert.py --no-send    # build everything, print the message only
    python daily_alert.py --demo       # made-up prices, to preview without keys

Settings come from environment variables (GitHub "Secrets" when scheduled):
    NGNMARKET_API_KEY                   NGX prices (free key from ngnmarket.com)
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
    EMAIL_USER, EMAIL_APP_PASSWORD, EMAIL_TO   (optional; Gmail app password)
    IMESSAGE_TO                         (Mac only) phone number or Apple ID email
    MONEY_TOKEN                         (optional) shows what Money bot says is ready to invest
    SMTP_HOST (default smtp.gmail.com), SMTP_PORT (default 465)
Educational tool only - not financial advice.
"""
import argparse
import html
import os
import platform
import re
import shutil
import subprocess
import smtplib
import sys
from datetime import datetime
from email.message import EmailMessage

import numpy as np
import pandas as pd
import requests

import data_sources as ds
import extended_hours as eh
import extras
import money_bot
from dashboard import build_html, load_portfolio, value_portfolio, write_dashboard
from screener import load_config, most_traded_bullish, run_screener, top


# ------------------------------------------------------------ demo ------

def demo_data(cfg, port):
    rng = np.random.default_rng(7)
    days = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=300)

    def walk(start, drift):
        return pd.Series(start * np.exp(np.cumsum(rng.normal(drift, 0.018, len(days)))), index=days)

    ngx_syms = set(cfg["ngx_watchlist"]) | set(port[port.market == "NGX"].symbol)
    us_syms = set(cfg["nasdaq_watchlist"]) | set(port[port.market == "NASDAQ"].symbol)
    ngx = {s: walk(rng.uniform(20, 600), rng.normal(0.0008, 0.0015)) for s in ngx_syms}
    us = {s: walk(rng.uniform(80, 500), rng.normal(0.0005, 0.0015)) for s in us_syms}
    actives = [{"symbol": f"ACT{i}", "name": f"Active Co {i}",
                "volume": float(rng.uniform(5e6, 9e7)), "avg_volume": float(rng.uniform(5e6, 6e7))}
               for i in range(30)]
    a_closes = {a["symbol"]: walk(rng.uniform(20, 400), rng.normal(0.001, 0.002)) for a in actives}
    return ngx, us, 1450.0, (actives, a_closes, {})


# --------------------------------------------------------- message ------

def build_message(hold, totals, screen, top_n, ext=None, extra_lines=None) -> str:
    e = html.escape
    lines = [f"<b>📊 Daily signals — {datetime.now():%a %d %b %Y}</b>"]
    if totals:
        arrow = "▲" if totals["day"] >= 0 else "▼"
        lines.append(
            f"\n<b>Portfolio</b> ₦{totals['value']:,.0f}\n"
            f"Today {arrow} {'−' if totals['day'] < 0 else '+'}₦{abs(totals['day']):,.0f} ({totals['day_pct'] * 100:+.1f}%) · "
            f"Total {totals['pnl_pct'] * 100:+.1f}%")
        if ext and ext[1]:
            et = ext[1]
            sign = "−" if et["change_usd"] < 0 else "+"
            lines.append(f"US since last close ({et['session']}): {sign}${abs(et['change_usd']):,.2f} "
                         f"({et['change_pct'] * 100:+.2f}%)")
        for r in hold.itertuples():
            sc = f" {int(r.score):+d}" if r.score is not None and not pd.isna(r.score) else ""
            label = r.signal if r.signal != "N/A" else "waiting for price history"
            lines.append(f"• {e(r.symbol)}: <b>{label}{sc}</b>"
                         + (f" · P&L {r.pnl_pct * 100:+.1f}%" if r.pnl_pct is not None and not pd.isna(r.pnl_pct) else ""))
    if not screen.empty:
        new = screen[screen.new_today]
        if len(new):
            lines.append("\n<b>🔔 New signals today</b>")
            for r in new.head(12).itertuples():
                lines.append(f"• {r.market} {e(r.symbol)} → <b>{r.signal}</b> ({r.score:+d}) · RSI {r.rsi:.0f}")
        # Bullish on NASDAQ: every US name on the watchlist with a BUY signal
        bull = screen[(screen.market == "NASDAQ") & (screen.signal == "BUY")]
        bull = bull.sort_values(["score", "chg_20d"], ascending=False)
        lines.append("\n<b>🟢 Bullish on NASDAQ</b>")
        if len(bull):
            for r in bull.itertuples():
                tag = " 🆕 turned bullish today" if r.new_today else f" · since {pd.Timestamp(r.signal_since):%d %b}"
                lines.append(f"• {e(r.symbol)} ({r.score:+d}) · ${r.close:,.2f} · 20-day {r.chg_20d * 100:+.1f}%{tag}")
        else:
            lines.append("None today — no BUY signals on your list.")
        for mkt in ("NGX",):
            b = top(screen, mkt, "BUY", top_n)
            s = top(screen, mkt, "SELL", top_n)
            if len(b) or len(s):
                lines.append(f"\n<b>{mkt}</b>")
                if len(b):
                    lines.append("BUY: " + ", ".join(f"{e(x)} ({y:+d})" for x, y in zip(b.symbol, b.score)))
                if len(s):
                    lines.append("SELL: " + ", ".join(f"{e(x)} ({y:+d})" for x, y in zip(s.symbol, s.score)))
    lines += extra_lines or []
    lines.append("\n<i>Full details in the attached dashboard. Educational tool only — not financial advice.</i>")
    msg = "\n".join(lines)
    return msg if len(msg) < 4000 else msg[:3990] + "…"


# ------------------------------------------------------------ send ------

def send_telegram(msg: str, attachment: str | None):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return "Telegram: skipped (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set)"
    base = f"https://api.telegram.org/bot{token}"
    r = requests.post(f"{base}/sendMessage", timeout=30, data={
        "chat_id": chat, "text": msg, "parse_mode": "HTML",
        "disable_web_page_preview": "true"})
    r.raise_for_status()
    if attachment:
        with open(attachment, "rb") as f:
            requests.post(f"{base}/sendDocument", timeout=60,
                          data={"chat_id": chat},
                          files={"document": (f"dashboard_{datetime.now():%Y-%m-%d}.html", f)}
                          ).raise_for_status()
    return "Telegram: sent"


def send_ntfy(msg: str, attachment: str | None, topic: str | None = None):
    """Push notification to the ntfy app on your phone (https://ntfy.sh)."""
    topic = (os.getenv("NTFY_TOPIC") or topic or "").strip()
    if not topic:
        return "ntfy: skipped (no ntfy_topic in config.json)"
    text = plain_text(msg)
    lines = text.split("\n")
    title = re.sub(r"[^\x20-\x7E]", "", lines[0].replace("—", "-")).strip(" -")
    title = re.sub(r"\s+", " ", title) or "Daily stock signals"
    body = "\n".join(lines[1:]).strip()
    headers = {"Title": title, "Tags": "chart_with_upwards_trend", "Priority": "default"}
    url = (os.getenv("DASHBOARD_URL") or "").strip()
    if url:
        headers["Click"] = url
        headers["Actions"] = f"view, Open dashboard, {url}"
    r = requests.post(f"https://ntfy.sh/{topic}", data=body.encode("utf-8"),
                      headers=headers, timeout=30)
    r.raise_for_status()
    return "ntfy: sent"


def send_email(msg: str, attachment: str | None):
    user = (os.getenv("EMAIL_USER") or "").strip()
    pwd = (os.getenv("EMAIL_APP_PASSWORD") or "").replace(" ", "").strip()
    to = (os.getenv("EMAIL_TO") or "").strip()
    if not (user and pwd and to):
        return "Email: skipped (EMAIL_USER / EMAIL_APP_PASSWORD / EMAIL_TO not set)"
    m = EmailMessage()
    m["Subject"] = f"Daily stock signals — {datetime.now():%d %b %Y}"
    m["From"], m["To"] = user, to
    body = "\n".join(l for l in msg.split("\n") if "Full details in the attached dashboard" not in l).rstrip()
    url = (os.getenv("DASHBOARD_URL") or "").strip()
    if url:
        body += f'\n\n<a href="{html.escape(url)}">Open my live dashboard</a>'
    m.set_content(plain_text(body))
    m.add_alternative(body.replace("\n", "<br>"), subtype="html")
    if attachment:
        with open(attachment, "rb") as f:
            m.add_attachment(f.read(), maintype="text", subtype="html",
                             filename=f"dashboard_{datetime.now():%Y-%m-%d}.html")
    host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    errors = []
    # Gmail offers two ways in: SSL on port 465, or STARTTLS on port 587. Try both.
    for method, port in (("ssl", 465), ("starttls", 587)):
        try:
            if method == "ssl":
                with smtplib.SMTP_SSL(host, port, timeout=60) as s:
                    s.login(user, pwd)
                    s.send_message(m)
            else:
                with smtplib.SMTP(host, port, timeout=60) as s:
                    s.ehlo(); s.starttls(); s.ehlo()
                    s.login(user, pwd)
                    s.send_message(m)
            return f"Email: sent (port {port})"
        except smtplib.SMTPAuthenticationError as e:
            raise RuntimeError("Gmail rejected the sign-in: check that EMAIL_USER is the Gmail "
                               "address the app password was made in, and that the app password "
                               f"is current ({e.smtp_code})")
        except Exception as e:
            errors.append(f"port {port}: {e}")
    raise RuntimeError("could not connect to Gmail - " + "; ".join(errors))


ICLOUD = os.path.expanduser("~/Library/Mobile Documents/com~apple~CloudDocs")


def plain_text(msg: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", "", msg))
    # iMessage: drop the closing note line
    lines = [l for l in text.split("\n") if not l.startswith("Full details in the attached dashboard")]
    return "\n".join(lines).rstrip()


def save_to_icloud(path: str):
    """Mac only: copy the dashboard to iCloud Drive so it opens on the iPhone."""
    if platform.system() != "Darwin" or not os.path.isdir(ICLOUD):
        return "iCloud: skipped (not a Mac with iCloud Drive)"
    dest = os.path.join(ICLOUD, "Trading Bot")
    os.makedirs(dest, exist_ok=True)
    shutil.copy(path, os.path.join(dest, "Dashboard.html"))
    return "iCloud: dashboard saved to iCloud Drive/Trading Bot"


def send_imessage(msg: str, attachment: str | None):
    to = os.getenv("IMESSAGE_TO")
    if not to:
        return "iMessage: skipped (IMESSAGE_TO not set)"
    if platform.system() != "Darwin":
        return "iMessage: skipped (only works on a Mac)"
    script = [
        "on run argv",
        'tell application "Messages"',
        "set svc to 1st account whose service type = iMessage",
        "send (item 2 of argv) to participant (item 1 of argv) of svc",
        "end tell",
        "end run",
    ]
    cmd = ["osascript"] + sum([["-e", line] for line in script], []) + [to, plain_text(msg)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "Messages did not accept the message")
    return "iMessage: sent"


# ------------------------------------------------------------ main ------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-send", action="store_true")
    ap.add_argument("--demo", action="store_true", help="use made-up prices")
    a = ap.parse_args()

    cfg, port = load_config(), load_portfolio()
    if a.demo:
        ngx, us, fx, (actives, a_closes, a_vols) = demo_data(cfg, port)
        print("DEMO MODE - prices are made up.")
    else:
        key = os.getenv("NGNMARKET_API_KEY")
        if key:
            try:
                n = ds.save_ngx_snapshot(ds.ngx_snapshot(key))
                print(f"NGX: saved today's prices for {n} stocks")
            except Exception as e:
                print(f"NGX snapshot failed: {e}")
            if cfg.get("ngx_history_source") == "chart":
                os.makedirs(ds.NGX_SEED, exist_ok=True)
                for sym in set(cfg.get("ngx_watchlist", [])) | set(port[port.market == "NGX"].symbol):
                    s = ds.ngx_chart(sym, key)
                    if s is not None and len(s):
                        s.rename("Close").rename_axis("Date").to_csv(
                            os.path.join(ds.NGX_SEED, f"{sym}.csv"))
        else:
            print("NGX: NGNMARKET_API_KEY not set - using saved/seed data only")
        ngx = ds.ngx_closes()
        us_syms = sorted(set(cfg.get("nasdaq_watchlist", [])) |
                         set(port[port.market == "NASDAQ"].symbol))
        us = ds.yahoo_closes(us_syms)
        fx = ds.usd_ngn_rate()
        print(f"NASDAQ: loaded {len(us)} of {len(us_syms)} tickers; USD/NGN = {fx}")
        try:
            actives = ds.most_active_nasdaq(50)
            a_closes, a_vols = ds.yahoo_history([a["symbol"] for a in actives])
            print(f"Most traded NASDAQ: checked {len(a_closes)} stocks")
        except Exception as e:
            print(f"Most traded NASDAQ list unavailable: {e}")
            actives, a_closes, a_vols = [], {}, {}

    screen, short = run_screener(cfg, ngx, us)
    hold, totals = value_portfolio(port, ngx, us, fx)
    active_bull = most_traded_bullish(actives, a_closes, a_vols, 10)
    ext = None
    if not a.demo:
        try:
            us_held = list(port[port.market != "NGX"].symbol)
            ext = eh.portfolio_extended(port, eh.intraday_bars(us_held), fx)
        except Exception as e:
            print(f"Extended-hours prices unavailable: {e}")
    try:
        ex = extras.build_extras(cfg, port, hold, ngx, us, screen)
    except Exception as e:
        print(f"Extras unavailable: {e}")
        ex = {"html": "", "lines": []}
    if not a.demo:
        try:
            extras.log_signals(screen, hold)
        except Exception as e:
            print(f"Signal log failed: {e}")
    cash_lines = []
    try:
        if not a.demo and os.getenv("MONEY_TOKEN"):
            money_bot.save_cash(money_bot.read_cash(os.getenv("MONEY_TOKEN")))
            print("Money bot: read")
        cash_lines = money_bot.alert_lines(money_bot.read_cash(os.getenv("MONEY_TOKEN")))
    except Exception as e:
        print(f"Money bot could not be read: {type(e).__name__}")
    path = write_dashboard(build_html(hold, totals, screen, short, cfg.get("top_n", 5),
                                      active_bull, ext, ex["html"]))
    msg = build_message(hold, totals, screen, cfg.get("top_n", 5), ext, cash_lines + list(ex["lines"]))
    print(f"Dashboard: {path}\n\n{msg}\n")

    try:
        print(save_to_icloud(path))
    except Exception as e:
        print(f"iCloud copy failed: {e}", file=sys.stderr)
    if not a.no_send:
        for fn in (send_imessage, send_telegram, send_email,
                   lambda m, p: send_ntfy(m, p, cfg.get("ntfy_topic"))):
            try:
                print(fn(msg, path))
            except Exception as e:
                name = "send_ntfy" if fn.__name__ == "<lambda>" else fn.__name__
                print(f"{name} failed: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
