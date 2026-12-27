"""Extra tools: risk guardrails, signal scorecard, calendar and trade journal.

Settings live in config.json ("risk") and in three simple CSV files you can edit
on GitHub: alerts.csv (price alerts), events.csv (dividend dates etc.) and
journal.csv (your trades). Educational tool only - not financial advice.
"""
import html
import os

import pandas as pd

from signals import add_indicators

HERE = os.path.dirname(os.path.abspath(__file__))
CUR = {"NGX": "₦", "NASDAQ": "$"}


# ------------------------------------------------------------ helpers ----

def _csv(name: str, cols: list[str]) -> pd.DataFrame:
    path = os.path.join(HERE, name)
    if not os.path.exists(path):
        return pd.DataFrame(columns=cols)
    df = pd.read_csv(path, dtype=str).fillna("")
    df.columns = [c.strip().lower() for c in df.columns]
    for c in cols:
        if c not in df:
            df[c] = ""
    return df[[c for c in df.columns]]


def _num(v):
    try:
        return float(str(v).replace(",", "").replace("₦", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return None


def _money(v, cur="₦", dp=2):
    if v is None or pd.isna(v):
        return "–"
    return f"{'−' if v < 0 else ''}{cur}{abs(v):,.{dp}f}"


def _pct(v):
    if v is None or pd.isna(v):
        return "–"
    return f"{v * 100:+.1f}%".replace("-", "−")


def _chg(v, text=None):
    if v is None or pd.isna(v):
        return "–"
    cls = "up" if v > 0 else "down" if v < 0 else ""
    arrow = "▲ " if v > 0 else "▼ " if v < 0 else ""
    return f'<span class="{cls}">{arrow}{text or _pct(v)}</span>'


def risk_settings(cfg: dict) -> dict:
    r = cfg.get("risk", {})
    return {"max_position": r.get("max_position_pct", 25) / 100,
            "stop": r.get("default_stop_pct", 15) / 100,
            "near": r.get("near_stop_pct", 3) / 100,
            "peak_days": r.get("stop_peak_days", 63)}


# ------------------------------------------------- 1. risk guardrails -----

def stop_levels(port: pd.DataFrame, ngx: dict, us: dict, cfg: dict) -> pd.DataFrame:
    """Stop level per holding: X% below the higher of your average cost and the
    highest close of the last ~3 months (so it rises as a winner rises)."""
    rs = risk_settings(cfg)
    rows = []
    for h in port.itertuples():
        s = (ngx if h.market == "NGX" else us).get(h.symbol)
        price = float(s.iloc[-1]) if s is not None and len(s) else None
        peak = float(s.tail(rs["peak_days"]).max()) if s is not None and len(s) else None
        own = _num(getattr(h, "stop_pct", ""))
        pct = own / 100 if own is not None and pd.notna(own) and own > 0 else rs["stop"]
        base = max(v for v in (h.avg_cost, peak) if v is not None)
        stop = base * (1 - pct)
        dist = (price / stop - 1) if price else None
        status = ("no price" if price is None else "BREACHED" if price <= stop
                  else "NEAR" if dist <= rs["near"] else "OK")
        rows.append({"symbol": h.symbol, "market": h.market, "price": price,
                     "avg_cost": h.avg_cost, "peak": peak, "stop_pct": pct,
                     "stop": stop, "distance": dist, "status": status})
    return pd.DataFrame(rows)


def concentration(hold: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    if hold.empty or "weight" not in hold:
        return pd.DataFrame()
    lim = risk_settings(cfg)["max_position"]
    t = hold[["symbol", "market", "weight"]].copy()
    t["over"] = t.weight > lim
    return t


# ------------------------------------------------ 2. signal scorecard -----

def signal_scorecard(series: dict, horizons=(5, 20, 60)) -> pd.DataFrame:
    """How prices moved after past BUY / SELL signals turned on (last ~2 years),
    compared with an average day. series = {symbol: close prices}."""
    events = {"BUY": {h: [] for h in horizons}, "SELL": {h: [] for h in horizons}}
    base = {h: [] for h in horizons}
    counts = {"BUY": 0, "SELL": 0}
    for sym, close in series.items():
        if close is None or len(close.dropna()) < 120:
            continue
        df = add_indicators(close)
        c = df["Close"]
        fwd = {h: c.shift(-h) / c - 1 for h in horizons}
        turned = df["Signal"] != df["Signal"].shift()
        turned.iloc[0] = False
        for sig in ("BUY", "SELL"):
            mask = turned & (df["Signal"] == sig)
            counts[sig] += int(mask.sum())
            for h in horizons:
                events[sig][h] += fwd[h][mask].dropna().tolist()
        for h in horizons:
            base[h] += fwd[h].dropna().tolist()
    rows = []
    for sig in ("BUY", "SELL"):
        r = {"signal": sig, "times": counts[sig]}
        for h in horizons:
            v = pd.Series(events[sig][h], dtype=float)
            r[f"avg_{h}"] = v.mean() if len(v) else None
            r[f"right_{h}"] = ((v > 0).mean() if sig == "BUY" else (v < 0).mean()) if len(v) else None
        rows.append(r)
    b = {"signal": "Any day", "times": None}
    for h in horizons:
        v = pd.Series(base[h], dtype=float)
        b[f"avg_{h}"] = v.mean() if len(v) else None
        b[f"right_{h}"] = (v > 0).mean() if len(v) else None
    rows.append(b)
    return pd.DataFrame(rows)


def log_signals(screen: pd.DataFrame, hold: pd.DataFrame, path: str | None = None):
    """Keep a running record of each day's signals (data/signal_log.csv)."""
    path = path or os.path.join(HERE, "data", "signal_log.csv")
    rows = []
    if screen is not None and not screen.empty:
        for r in screen.itertuples():
            rows.append({"date": pd.Timestamp(r.date).date().isoformat(), "symbol": r.symbol,
                         "market": r.market, "signal": r.signal, "score": r.score,
                         "close": round(r.close, 4)})
    if not rows:
        return
    new = pd.DataFrame(rows)
    old = pd.read_csv(path) if os.path.exists(path) else pd.DataFrame()
    allr = pd.concat([old, new]).drop_duplicates(["date", "symbol"], keep="last")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    allr.sort_values(["date", "symbol"]).to_csv(path, index=False)


# -------------------------------------------------------- 3. calendar -----

def upcoming_events(port: pd.DataFrame, days: int = 14) -> pd.DataFrame:
    """US earnings dates (automatic) + your own dates from events.csv."""
    today = pd.Timestamp.now(tz="Africa/Lagos").normalize().tz_localize(None)
    end = today + pd.Timedelta(days=days)
    rows = []
    us = port[port.market != "NGX"].symbol.tolist()
    if us:
        try:
            import yfinance as yf
            for sym in us:
                try:
                    cal = yf.Ticker(sym).calendar or {}
                    dates = cal.get("Earnings Date") if isinstance(cal, dict) else None
                    for d in (dates or [])[:1]:
                        rows.append({"date": pd.Timestamp(d), "symbol": sym,
                                     "event": "Earnings results", "note": "price often moves sharply"})
                except Exception:
                    pass
        except Exception:
            pass
    ev = _csv("events.csv", ["date", "symbol", "event", "note"])
    for r in ev.itertuples():
        d = pd.to_datetime(r.date, errors="coerce", dayfirst=False)
        if pd.notna(d):
            rows.append({"date": d, "symbol": r.symbol.upper(), "event": r.event, "note": r.note})
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["date"]).dt.tz_localize(None).dt.normalize()
    df = df[(df.date >= today) & (df.date <= end)].sort_values("date")
    df["days"] = (df.date - today).dt.days
    return df.reset_index(drop=True)


# --------------------------------------------------------- 4. journal -----

def journal_report(ngx: dict, us: dict) -> tuple[pd.DataFrame, dict]:
    j = _csv("journal.csv", ["date", "symbol", "market", "action", "shares", "price", "reason"])
    rows = []
    for r in j.itertuples():
        sym, mkt = r.symbol.strip().upper(), r.market.strip().upper() or "NGX"
        price, shares = _num(r.price), _num(r.shares)
        if not sym or price is None:
            continue
        s = (ngx if mkt == "NGX" else us).get(sym)
        now = float(s.iloc[-1]) if s is not None and len(s) else None
        act = r.action.strip().upper()
        move = (now / price - 1) if now else None
        # a BUY did well if the price rose since; a SELL did well if it fell since
        result = move if act == "BUY" else (-move if move is not None else None)
        rows.append({"date": r.date, "symbol": sym, "market": mkt, "action": act,
                     "shares": shares, "price": price, "now": now, "result": result,
                     "reason": r.reason})
    t = pd.DataFrame(rows)
    if t.empty:
        return t, {}
    scored = t.dropna(subset=["result"])
    summary = {"trades": len(t),
               "good": (scored.result > 0).mean() if len(scored) else None,
               "avg": scored.result.mean() if len(scored) else None}
    return t, summary


# ------------------------------------------------- dashboard section ------

def build_extras(cfg, port, hold, ngx, us, screen=None):
    """Returns {'html': dashboard sections, 'lines': lines for the daily alert}."""
    lines, parts = [], []
    rs = risk_settings(cfg)

    # risk
    conc = concentration(hold, cfg)
    stops = stop_levels(port, ngx, us, cfg)
    warn = []
    for r in conc[conc.over].itertuples() if not conc.empty else []:
        warn.append(f"{r.symbol} is {r.weight * 100:.0f}% of your portfolio (limit {rs['max_position'] * 100:.0f}%)")
    for r in stops.itertuples():
        if r.status == "BREACHED":
            warn.append(f"{r.symbol} is below its stop of {_money(r.stop, CUR[r.market])}")
        elif r.status == "NEAR":
            warn.append(f"{r.symbol} is within {r.distance * 100:.1f}% of its stop ({_money(r.stop, CUR[r.market])})")
    if warn:
        lines.append("\n<b>⚠️ Risk check</b>")
        lines += [f"• {html.escape(w)}" for w in warn]

    crow = ""
    for r in conc.itertuples() if not conc.empty else []:
        w = min(r.weight / max(conc.weight.max(), rs["max_position"]) * 100, 100)
        lim = rs["max_position"] / max(conc.weight.max(), rs["max_position"]) * 100
        flag = " <b class='down'>⚠</b>" if r.over else ""
        crow += (f"<div class='bar-row'><span class='bar-name'>{html.escape(r.symbol)}</span>"
                 f"<span class='bar-track' style='position:relative'><span class='bar' style='width:{w:.1f}%'></span>"
                 f"<span style='position:absolute;left:{lim:.1f}%;top:-3px;bottom:-3px;border-left:2px dashed var(--ink2)'></span></span>"
                 f"<span class='bar-val'>{r.weight * 100:.0f}%{flag}</span></div>")
    srow = ""
    for r in stops.itertuples():
        c = CUR[r.market]
        badge = {"BREACHED": "sell", "NEAR": "hold", "OK": "buy"}.get(r.status, "na")
        label = {"BREACHED": "▼ Below", "NEAR": "● Near", "OK": "▲ OK"}.get(r.status, r.status)
        srow += (f"<tr><td><b>{html.escape(r.symbol)}</b> <span class='badge {badge}'>{label}</span>"
                 f"<div class='small muted'>stop {r.stop_pct * 100:.0f}% below peak/cost</div></td>"
                 f"<td class='num'>{_money(r.price, c)}</td><td class='num'>{_money(r.stop, c)}</td>"
                 f"<td class='num'>{_pct(r.distance)}</td></tr>")
    parts.append(f"""
<h2>Risk check</h2>
<div class="card"><h4 style="margin-top:0">Share of portfolio vs your {rs['max_position'] * 100:.0f}% limit (dashed line) · ⚠ = over limit</h4>
{crow or '<p class="muted">No holdings.</p>'}</div>
<div class="card scroll"><h4 style="margin-top:0">Stop-loss levels</h4><table class="t">
<tr><th>Stock</th><th class="num">Price</th><th class="num">Stop</th><th class="num">Room</th></tr>
{srow}</table>
<p class="small muted">Each stop sits {rs['stop'] * 100:.0f}% below the higher of your average cost and the stock's
highest close in the last 3 months, so it moves up as a winner rises. Example: bought at ₦100, peak ₦150 →
stop ₦127.50. Change the % in config.json, or per stock with a stop_pct column in portfolio.csv.</p></div>""")

    # calendar
    try:
        ev = upcoming_events(port)
    except Exception:
        ev = pd.DataFrame()
    if not ev.empty:
        soon = ev[ev.days <= 7]
        if len(soon):
            lines.append("\n<b>📅 Coming up</b>")
            for r in soon.itertuples():
                when = "today" if r.days == 0 else f"in {r.days} day{'s' if r.days != 1 else ''}"
                lines.append(f"• {html.escape(r.symbol)}: {html.escape(r.event)} {when} ({r.date:%a %d %b})")
    erow = "".join(f"<tr><td>{r.date:%a %d %b}</td><td><b>{html.escape(r.symbol)}</b></td>"
                   f"<td>{html.escape(r.event)}<div class='small muted'>{html.escape(str(r.note))}</div></td>"
                   f"<td class='num'>{'today' if r.days == 0 else f'{r.days}d'}</td></tr>"
                   for r in ev.itertuples()) if not ev.empty else ""
    parts.append(f"""
<h2>Coming up (next 2 weeks)</h2>
<div class="card scroll"><table class="t"><tr><th>Date</th><th>Stock</th><th>Event</th><th class="num">In</th></tr>
{erow or '<tr><td colspan="4" class="muted">Nothing in the next 2 weeks.</td></tr>'}</table>
<p class="small muted">US earnings dates are found automatically. Add NGX dividend qualification dates,
AGMs or anything else to events.csv (date, symbol, event, note).</p></div>""")

    # scorecard
    syms = set(cfg.get("nasdaq_watchlist", [])) | set(port.symbol)
    series = {s: v for s, v in {**ngx, **us}.items() if s in syms}
    try:
        sc = signal_scorecard(series)
    except Exception:
        sc = pd.DataFrame()
    if not sc.empty:
        def cell(v, pct=True):
            if v is None or pd.isna(v):
                return "–"
            if not pct:
                return f"{v * 100:.0f}%"
            return f'<span class="{"up" if v > 0 else "down" if v < 0 else ""}">{_pct(v)}</span>'
        srows = ""
        for r in sc.to_dict("records"):
            name = {"BUY": "After a BUY signal", "SELL": "After a SELL signal", "Any day": "Any day (comparison)"}[r["signal"]]
            t = r["times"]
            times = "" if t is None or pd.isna(t) else f"<div class='small muted'>{int(t)} times</div>"
            srows += (f"<tr><td><b>{name}</b>{times}</td><td class='num'>{cell(r['avg_5'])}</td>"
                      f"<td class='num'>{cell(r['avg_20'])}</td><td class='num'>{cell(r['avg_60'])}</td>"
                      f"<td class='num'>{cell(r['right_20'], pct=False)}</td></tr>")
        parts.append(f"""
<h2>Signal scorecard</h2>
<div class="card scroll"><table class="t">
<tr><th>When</th><th class="num">5d</th><th class="num">20d</th><th class="num">60d</th><th class="num">Right</th></tr>
{srows}</table>
<p class="small muted">Average price move after each time a signal switched on, over the last ~2 years, for your
watchlist and holdings. 5d / 20d / 60d = trading days later. "Right" = how often, after 20 days, the price had risen after a BUY or fallen after a SELL ("Any day" shows how often prices
simply rose). Signals are only worth following if they beat "Any day". Past results don't guarantee future ones.</p></div>""")

    # journal
    jt, js = journal_report(ngx, us)
    if not jt.empty:
        jrow = ""
        for r in jt.itertuples():
            c = CUR.get(r.market, "")
            jrow += (f"<tr><td>{html.escape(str(r.date))}<div class='small muted'>{r.action}</div></td>"
                     f"<td><b>{html.escape(r.symbol)}</b><div class='small muted'>{html.escape(str(r.reason))[:60]}</div></td>"
                     f"<td class='num'>{_money(r.price, c)}</td><td class='num'>{_money(r.now, c)}</td>"
                     f"<td class='num'>{_chg(r.result)}</td></tr>")
        good = f"{js['good'] * 100:.0f}%" if js.get("good") is not None else "–"
        summ = (f"<p class='small muted' style='margin-top:0'>{js['trades']} trades · {good} worked out so far · "
                f"average result {_pct(js.get('avg'))}</p>")
    else:
        jrow, summ = '<tr><td colspan="5" class="muted">No trades recorded yet.</td></tr>', ""
    parts.append(f"""
<h2>Trade journal</h2>
<div class="card scroll">{summ}<table class="t">
<tr><th>Date</th><th>Stock / reason</th><th class="num">Price</th><th class="num">Now</th><th class="num">Result</th></tr>
{jrow}</table>
<p class="small muted">Add each buy or sell to journal.csv (date, symbol, market, action, shares, price, reason).
A BUY counts as working if the price has risen since; a SELL if it has fallen since.</p></div>""")

    return {"html": "\n".join(parts), "lines": lines}
