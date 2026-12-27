"""How your US holdings are doing outside regular trading hours.

US sessions (New York time; Lagos is 6 hours ahead in winter, 5 in summer):
  Pre-market   4:00am - 9:30am
  Regular      9:30am - 4:00pm
  After-hours  4:00pm - 8:00pm
  (pause)      8:00pm - 9:00pm
  Overnight    9:00pm - 4:00am   (Nasdaq / NYSE Arca, since 6 Dec 2026)

For each US holding this shows the last regular close, then the price at the end
of each session since that close, and the latest price - all compared with the
close. Educational tool only - not financial advice.
"""
from datetime import time

import pandas as pd

NY = "America/New_York"
LAGOS = "Africa/Lagos"
SESSIONS = ["After-hours", "Overnight", "Pre-market"]


def session_of(ts: pd.Timestamp) -> str:
    t = ts.tz_convert(NY).time()
    if time(4, 0) <= t < time(9, 30):
        return "Pre-market"
    if time(9, 30) <= t < time(16, 0):
        return "Regular"
    if time(16, 0) <= t < time(20, 0):
        return "After-hours"
    if time(20, 0) <= t < time(21, 0):
        return "Pause"
    return "Overnight"


def intraday_bars(tickers: list[str]) -> dict[str, pd.Series]:
    """5-minute prices including extended hours for the last few days."""
    import yfinance as yf
    if not tickers:
        return {}
    df = yf.download(tickers, period="5d", interval="5m", prepost=True,
                     auto_adjust=False, progress=False, group_by="ticker", threads=True)
    out = {}
    for t in tickers:
        try:
            if isinstance(df.columns, pd.MultiIndex):
                lvl0 = df.columns.get_level_values(0)
                s = df[t]["Close"] if t in lvl0 else df["Close"][t]
            else:
                s = df["Close"]
            s = s.dropna()
            idx = pd.to_datetime(s.index)
            s.index = idx.tz_localize("UTC") if idx.tz is None else idx
            if len(s):
                out[t] = s
        except Exception:
            pass
    return out


def analyse(bars: pd.Series) -> dict | None:
    """Close of the last completed regular session, then each later session."""
    if bars is None or len(bars) < 2:
        return None
    ny = bars.copy()
    ny.index = ny.index.tz_convert(NY)
    sess = pd.Series([session_of(ts) for ts in ny.index], index=ny.index)
    latest_ts, latest = ny.index[-1], float(ny.iloc[-1])
    reg = ny[sess == "Regular"]
    if reg.empty:
        return None
    days = sorted(set(reg.index.date))
    now_session = sess.iloc[-1]
    # if the regular session is running now, compare with the previous day's close
    done = days[-2] if now_session == "Regular" and len(days) > 1 else days[-1]
    if now_session == "Regular" and len(days) == 1:
        return None
    last_reg = reg[[d == done for d in reg.index.date]]
    close_ts, close = last_reg.index[-1], float(last_reg.iloc[-1])
    after = ny[ny.index > close_ts]
    after_sess = sess[sess.index > close_ts]
    res = {"close": close, "close_time": close_ts, "now": latest,
           "now_time": latest_ts, "now_session": now_session}
    for name in SESSIONS:
        part = after[after_sess == name]
        res[name] = float(part.iloc[-1]) if len(part) else None
    if now_session == "Regular":
        res["Regular"] = latest
    return res


def portfolio_extended(port: pd.DataFrame, bars: dict, fx: float | None):
    """Table of US holdings with session-by-session moves, plus totals."""
    rows = []
    for h in port[port.market != "NGX"].itertuples():
        a = analyse(bars.get(h.symbol))
        if not a:
            rows.append({"symbol": h.symbol, "shares": h.shares, "close": None})
            continue
        row = {"symbol": h.symbol, "shares": h.shares, **a}
        for name in SESSIONS + ["now"]:
            v = a.get(name)
            row[f"{name}_pct"] = (v / a["close"] - 1) if v else None
        row["change_usd"] = (a["now"] - a["close"]) * h.shares
        rows.append(row)
    t = pd.DataFrame(rows)
    if t.empty or "change_usd" not in t:
        return t, {}
    priced = t.dropna(subset=["close"])
    base = (priced.close * priced.shares).sum()
    chg = priced.change_usd.sum()
    latest = priced.sort_values("now_time").iloc[-1]
    totals = {"change_usd": chg, "change_pct": chg / base if base else 0,
              "change_ngn": chg * fx if fx else None,
              "session": latest.now_session,
              "as_of": pd.Timestamp(latest.now_time).tz_convert(LAGOS)}
    return t, totals


def print_report(port: pd.DataFrame, fx: float | None = None):
    """Quick text check - used by the notebook's last box."""
    us = port[port.market != "NGX"]
    t, tot = portfolio_extended(port, intraday_bars(list(us.symbol)), fx)
    if not tot:
        print("No extended-hours prices available right now.")
        return
    print(f"US holdings vs last close — now in: {tot['session']} "
          f"(prices as of {tot['as_of']:%a %d %b, %I:%M %p} Lagos time)\n")
    fmt = lambda v: "     –" if v is None or pd.isna(v) else f"{v * 100:+6.2f}%"
    print(f"{'Stock':<7}{'Close':>10}{'After-hrs':>11}{'Overnight':>11}{'Pre-mkt':>10}{'Now':>10}{'$ change':>11}")
    for r in t.to_dict("records"):
        if r.get("close") is None or pd.isna(r.get("close")):
            print(f"{r['symbol']:<7}   no intraday data")
            continue
        print(f"{r['symbol']:<7}{r['close']:>10,.2f}{fmt(r['After-hours_pct']):>11}"
              f"{fmt(r['Overnight_pct']):>11}{fmt(r['Pre-market_pct']):>10}"
              f"{fmt(r['now_pct']):>10}{r['change_usd']:>+11,.2f}")
    sign = lambda v: "−" if v < 0 else "+"
    ngn = (f"  (≈ {sign(tot['change_ngn'])}₦{abs(tot['change_ngn']):,.0f})"
           if tot.get("change_ngn") else "")
    print(f"\nTotal since close: {sign(tot['change_usd'])}${abs(tot['change_usd']):,.2f} "
          f"({tot['change_pct'] * 100:+.2f}%){ngn}")
    print("– means no trades recorded in that session by the price feed.")
