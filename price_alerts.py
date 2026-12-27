"""Intraday price alerts - run every 30 minutes on weekdays by GitHub.

Checks, while each market is open:
  - your own price alerts in alerts.csv (symbol, market, condition, price, note)
  - stop-loss levels for your holdings (see Risk check on the dashboard)
and sends a push notification to the ntfy app. Each alert is sent at most once
a day. Educational tool only - not financial advice.
"""
import json
import os
from datetime import datetime, time
from zoneinfo import ZoneInfo

import pandas as pd
import requests

import data_sources as ds
from dashboard import load_portfolio
from extras import _csv, _num, stop_levels
from screener import load_config

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "data", "alert_state.json")
LAGOS, NY = ZoneInfo("Africa/Lagos"), ZoneInfo("America/New_York")
CUR = {"NGX": "₦", "NASDAQ": "$"}


def market_open(market: str, now: datetime) -> bool:
    if market == "NGX":
        t = now.astimezone(LAGOS)
        return t.weekday() < 5 and time(10, 0) <= t.time() <= time(14, 45)
    t = now.astimezone(NY)
    return t.weekday() < 5 and time(9, 30) <= t.time() <= time(16, 5)


def live_us_prices(symbols: list[str]) -> dict[str, float]:
    if not symbols:
        return {}
    import yfinance as yf
    df = yf.download(symbols, period="1d", interval="5m", progress=False,
                     group_by="ticker", threads=True, auto_adjust=False)
    out = {}
    for s in symbols:
        try:
            if isinstance(df.columns, pd.MultiIndex):
                col = df[s]["Close"] if s in df.columns.get_level_values(0) else df["Close"][s]
            else:
                col = df["Close"]
            col = col.dropna()
            if len(col):
                out[s] = float(col.iloc[-1])
        except Exception:
            pass
    return out


def notify(topic: str, title: str, body: str, url: str | None):
    headers = {"Title": title.encode("ascii", "ignore").decode(), "Tags": "rotating_light",
               "Priority": "high"}
    if url:
        headers["Click"] = url
    requests.post(f"https://ntfy.sh/{topic}", data=body.encode("utf-8"),
                  headers=headers, timeout=30).raise_for_status()


def main():
    now = datetime.now(tz=LAGOS)
    cfg, port = load_config(), load_portfolio()
    topic = (os.getenv("NTFY_TOPIC") or cfg.get("ntfy_topic") or "").strip()
    url = (os.getenv("DASHBOARD_URL") or "").strip() or None
    open_ngx, open_us = market_open("NGX", now), market_open("NASDAQ", now)
    print(f"{now:%a %d %b %H:%M} Lagos · NGX open: {open_ngx} · US open: {open_us}")
    if not (open_ngx or open_us):
        print("Both markets closed - nothing to check.")
        return

    alerts = _csv("alerts.csv", ["symbol", "market", "condition", "price", "note"])
    alerts["symbol"] = alerts["symbol"].str.strip().str.upper()
    alerts["market"] = alerts["market"].str.strip().str.upper().replace("", "NGX")

    # live prices for the markets that are open
    live = {}
    if open_ngx:
        key = os.getenv("NGNMARKET_API_KEY")
        if key:
            try:
                snap = ds.ngx_snapshot(key)
                live.update({("NGX", r.symbol): r.close for r in snap.itertuples()})
            except Exception as e:
                print(f"NGX prices failed: {e}")
    if open_us:
        us_syms = sorted(set(port[port.market != "NGX"].symbol) |
                         set(alerts[alerts.market != "NGX"].symbol))
        try:
            live.update({("NASDAQ", s): p for s, p in live_us_prices(us_syms).items()})
        except Exception as e:
            print(f"US prices failed: {e}")

    triggered = []
    for a in alerts.itertuples():
        p, target = live.get((a.market, a.symbol)), _num(a.price)
        cond = a.condition.strip().lower()
        if p is None or target is None:
            continue
        if (cond == "above" and p >= target) or (cond == "below" and p <= target):
            c = CUR.get(a.market, "")
            triggered.append((f"alert:{a.symbol}:{cond}:{target}",
                              f"{a.symbol} {cond} {c}{target:,.2f}",
                              f"{a.symbol} is now {c}{p:,.2f} ({cond} your {c}{target:,.2f} level). {a.note}".strip()))

    # stop-losses, using today's live price on top of saved history
    ngx_hist = ds.ngx_closes(list(port[port.market == "NGX"].symbol))
    us_hist = ds.yahoo_closes(list(port[port.market != "NGX"].symbol), "6mo") if open_us else {}
    for (mkt, sym), p in live.items():
        target = ngx_hist if mkt == "NGX" else us_hist
        if sym in target:
            s = target[sym].copy()
            s.loc[pd.Timestamp(now.date())] = p
            target[sym] = s.sort_index()
    held_open = port[port.market.map(lambda m: open_ngx if m == "NGX" else open_us)]
    for r in stop_levels(held_open, ngx_hist, us_hist, cfg).itertuples():
        if r.status == "BREACHED" and (r.market, r.symbol) in live:
            c = CUR.get(r.market, "")
            triggered.append((f"stop:{r.symbol}",
                              f"{r.symbol} hit its stop-loss",
                              f"{r.symbol} is {c}{r.price:,.2f}, below your stop of {c}{r.stop:,.2f}. "
                              f"Time to review this position."))

    state = {}
    if os.path.exists(STATE):
        try:
            state = json.load(open(STATE))
        except Exception:
            state = {}
    today = now.date().isoformat()
    sent_today = set(state.get(today, []))
    new = [t for t in triggered if t[0] not in sent_today]
    print(f"Conditions met: {len(triggered)} · new: {len(new)}")
    if not topic:
        print("ntfy: skipped (no ntfy_topic in config.json)")
        return
    for key, title, body in new:
        try:
            notify(topic, title, body, url)
            sent_today.add(key)
            print(f"ntfy: sent - {title}")
        except Exception as e:
            print(f"ntfy failed: {e}")
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump({today: sorted(sent_today)}, open(STATE, "w"), indent=1)


if __name__ == "__main__":
    main()
