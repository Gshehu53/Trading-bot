"""Portfolio dashboard: values your holdings (portfolio.csv) at the latest prices,
adds today's signal for each, and writes a single HTML page that opens on any
phone or laptop - output/dashboard.html.

    python dashboard.py
Educational tool only - not financial advice.
"""
import html
import os
from datetime import datetime

import pandas as pd

from signals import summarise

HERE = os.path.dirname(os.path.abspath(__file__))
CUR = {"NGX": "₦", "NASDAQ": "$"}


def load_portfolio(path: str | None = None) -> pd.DataFrame:
    path = path or os.path.join(HERE, "portfolio.csv")
    if not os.path.exists(path):
        return pd.DataFrame(columns=["symbol", "market", "shares", "avg_cost"])
    p = pd.read_csv(path)
    p.columns = [c.strip().lower() for c in p.columns]
    p["symbol"] = p["symbol"].str.strip().str.upper()
    p["market"] = p["market"].str.strip().str.upper()
    return p


def value_portfolio(port: pd.DataFrame, ngx: dict, us: dict, fx: float | None):
    """Returns (holdings table, totals dict). Totals are in naira."""
    rows = []
    for h in port.itertuples():
        series = (ngx if h.market == "NGX" else us).get(h.symbol)
        price = float(series.iloc[-1]) if series is not None and len(series) else None
        prev = float(series.iloc[-2]) if series is not None and len(series) > 1 else price
        sig = summarise(h.symbol, h.market, series) if series is not None else None
        to_ngn = 1.0 if h.market == "NGX" else (fx or 0)
        value = price * h.shares if price else None
        cost = h.avg_cost * h.shares
        rows.append({
            "symbol": h.symbol, "market": h.market, "shares": h.shares,
            "avg_cost": h.avg_cost, "price": price, "value": value, "cost": cost,
            "pnl": (value - cost) if value else None,
            "pnl_pct": (value / cost - 1) if value and cost else None,
            "day_chg": (price / prev - 1) if price and prev else None,
            "value_ngn": (value or 0) * to_ngn,
            "day_ngn": ((price - prev) * h.shares * to_ngn) if price else 0,
            "cost_ngn": cost * to_ngn if price else 0,  # no price yet: leave out of totals
            "signal": sig["signal"] if sig else "N/A",
            "score": sig["score"] if sig else None,
            "reasons": sig["reasons"] if sig else ("not enough price history yet" if price else "no price data yet - not included in totals"),
        })
    t = pd.DataFrame(rows)
    if t.empty:
        return t, {}
    total = t.value_ngn.sum()
    t["weight"] = t.value_ngn / total if total else 0
    totals = {
        "value": total, "cost": t.cost_ngn.sum(),
        "pnl": total - t.cost_ngn.sum(),
        "pnl_pct": total / t.cost_ngn.sum() - 1 if t.cost_ngn.sum() else 0,
        "day": t.day_ngn.sum(),
        "day_pct": t.day_ngn.sum() / (total - t.day_ngn.sum()) if total else 0,
        "fx": fx,
    }
    return t.sort_values("value_ngn", ascending=False), totals


# ------------------------------------------------------------- HTML -----

def _money(v, cur="₦", dp=0):
    if v is None or pd.isna(v):
        return "–"
    sign = "−" if v < 0 else ""
    return f"{sign}{cur}{abs(v):,.{dp}f}"


def _pct(v, signed=True):
    if v is None or pd.isna(v):
        return "–"
    s = f"{v * 100:+.1f}%" if signed else f"{v * 100:.1f}%"
    return s.replace("-", "−")


def _chg(v, text=None):
    """Gain/loss text: arrow + sign + colour, never colour alone."""
    if v is None or pd.isna(v):
        return "–"
    cls = "up" if v > 0 else "down" if v < 0 else ""
    arrow = "▲ " if v > 0 else "▼ " if v < 0 else ""
    return f'<span class="{cls}">{arrow}{text or _pct(v)}</span>'


def _badge(signal, score=None):
    icon = {"BUY": "▲", "SELL": "▼", "HOLD": "●"}.get(signal, "·")
    sc = f" {int(score):+d}" if score is not None and not pd.isna(score) else ""
    return f'<span class="badge {signal.lower().replace("/", "")}">{icon} {signal}{sc}</span>'


def _screen_rows(df):
    if df is None or df.empty:
        return '<tr><td colspan="4" class="muted">None today</td></tr>'
    out = []
    for r in df.itertuples():
        out.append(
            f"<tr><td><b>{html.escape(r.symbol)}</b>"
            f"<div class='small muted'>{_money(r.close, CUR[r.market], 2)} · since "
            f"{pd.Timestamp(r.signal_since):%d %b}</div></td>"
            f"<td>{_badge(r.signal, r.score)}</td>"
            f"<td class='num'>{r.rsi:.0f}</td>"
            f"<td class='num'>{_chg(r.chg_20d)}</td></tr>")
    return "\n".join(out)


def _vol(v):
    if v is None or pd.isna(v):
        return "–"
    for div, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= div:
            return f"{v / div:.1f}{unit}"
    return f"{v:,.0f}"


def _active_rows(df):
    if df is None or df.empty:
        return ('<tr><td colspan="5" class="muted">None right now — none of today\'s most traded '
                'NASDAQ stocks has a BUY signal, or the list could not be loaded.</td></tr>')
    out = []
    for r in df.itertuples():
        rel = (f"{r.rel_volume:.1f}× avg" if r.rel_volume is not None and not pd.isna(r.rel_volume) else "")
        out.append(
            f"<tr><td><b>{html.escape(r.symbol)}</b>"
            f"<div class='small muted'>{html.escape(str(r.name)[:28])} · {_money(r.close, '$', 2)}</div></td>"
            f"<td>{_badge(r.signal, r.score)}</td>"
            f"<td class='num'>{_vol(r.volume)}<div class='small muted'>{rel}</div></td>"
            f"<td class='num'>{_chg(r.chg_20d)}</td></tr>")
    return "\n".join(out)


ACTIVE_HEAD = ("<tr><th>Stock</th><th>Signal</th><th class='num'>Shares traded</th>"
               "<th class='num'>20-day</th></tr>")


SCREEN_HEAD = ("<tr><th>Stock</th><th>Signal</th><th class='num'>RSI</th>"
               "<th class='num'>20-day</th></tr>")


def build_html(hold: pd.DataFrame, totals: dict, screen: pd.DataFrame,
               too_short: list, top_n: int = 5, active_bull: pd.DataFrame | None = None,
               ext: tuple | None = None, extra_html: str = "") -> str:
    from screener import top
    now = datetime.now().strftime("%a %d %b %Y, %H:%M")

    # stat tiles
    if totals:
        tiles = f"""
<div class="tiles">
  <div class="tile"><div class="label">Portfolio value</div>
    <div class="hero">{_money(totals['value'])}</div></div>
  <div class="tile"><div class="label">Total gain / loss</div>
    <div class="hero">{_chg(totals['pnl'], _money(totals['pnl']))}</div>
    <div class="small muted">{_pct(totals['pnl_pct'])} on cost of {_money(totals['cost'])}</div></div>
  <div class="tile"><div class="label">Today</div>
    <div class="hero">{_chg(totals['day'], _money(totals['day']))}</div>
    <div class="small muted">{_pct(totals['day_pct'])}</div></div>
</div>
<p class="small muted">Totals in naira. US holdings converted at
{'$1 = ₦' + format(totals['fx'], ',.0f') if totals.get('fx') else 'no FX rate available (US holdings excluded from totals)'}.
Holdings with no price data yet are left out of the totals.</p>"""
    else:
        tiles = '<p class="muted">Add your holdings to portfolio.csv to see them here.</p>'

    # allocation bars (single series -> one hue, no legend; values labelled)
    bars = ""
    if not hold.empty:
        maxw = hold.weight.max() or 1
        for r in hold.itertuples():
            w = r.weight / maxw * 100
            tip = (f"{r.symbol}: {_pct(r.weight, False)} of portfolio · "
                   f"{_money(r.value_ngn)}")
            bars += (f'<div class="bar-row" tabindex="0" data-tip="{html.escape(tip)}">'
                     f'<span class="bar-name">{html.escape(r.symbol)}</span>'
                     f'<span class="bar-track"><span class="bar" style="width:{w:.1f}%"></span></span>'
                     f'<span class="bar-val">{_pct(r.weight, False)}</span></div>')

    # holdings as cards (readable on a phone)
    hrows = ""
    for r in hold.itertuples():
        c = CUR.get(r.market, "")
        hrows += (
            f"<div class='holding'><div class='hold-top'><span><b>{html.escape(r.symbol)}</b> "
            f"<span class='small muted'>{r.market}</span></span>{_badge(r.signal, r.score)}</div>"
            f"<div class='hold-mid'><span>{_money(r.value, c)}</span>"
            f"<span>{_chg(r.pnl, _money(r.pnl, c))} <span class='small'>({_pct(r.pnl_pct)})</span></span></div>"
            f"<div class='small muted'>{r.shares:,.0f} shares · avg {_money(r.avg_cost, c, 2)} · "
            f"now {_money(r.price, c, 2)} {_chg(r.day_chg)} today</div>"
            f"<div class='small muted'>{html.escape(r.reasons)}</div></div>")

    # US holdings outside regular hours
    ext_html = ""
    if ext and ext[1]:
        et, etot = ext
        def pc(v):
            return "–" if v is None or pd.isna(v) else _chg(v, _pct(v).replace("+", "+"))
        erows = ""
        for r in et.to_dict("records"):
            if r.get("close") is None or pd.isna(r.get("close")):
                erows += f"<tr><td><b>{html.escape(r['symbol'])}</b></td><td colspan='4' class='muted'>no intraday data</td></tr>"
                continue
            erows += (f"<tr><td><b>{html.escape(r['symbol'])}</b>"
                      f"<div class='small muted'>close {_money(r['close'], '$', 2)}</div></td>"
                      f"<td class='num'>{pc(r['After-hours_pct'])}</td>"
                      f"<td class='num'>{pc(r['Overnight_pct'])}</td>"
                      f"<td class='num'>{pc(r['Pre-market_pct'])}</td>"
                      f"<td class='num'><b>{pc(r['now_pct'])}</b>"
                      f"<div class='small'>{_chg(r['change_usd'], _money(r['change_usd'], '$', 2))}</div></td></tr>")
        ngn = (f" · ≈ {_money(etot['change_ngn'])}" if etot.get("change_ngn") else "")
        ext_html = f"""
<h2>US holdings outside regular hours</h2>
<div class="tiles"><div class="tile"><div class="label">Since last close · now: {etot['session']}</div>
<div class="hero">{_chg(etot['change_usd'], _money(etot['change_usd'], '$', 2))}</div>
<div class="small muted">{_pct(etot['change_pct'])}{ngn} · prices as of {etot['as_of']:%a %d %b, %I:%M %p} Lagos time</div></div></div>
<div class="card scroll"><table class="t">
<tr><th>Stock</th><th class="num">After-hours</th><th class="num">Overnight</th><th class="num">Pre-market</th><th class="num">Now</th></tr>
{erows}</table>
<p class="small muted">Each column is the price at the end of that session compared with the last regular close.
Lagos times (winter): after-hours 10pm–2am, overnight 3am–10am, pre-market 10am–3:30pm, regular 3:30pm–10pm.
– means no trades recorded in that session.</p></div>"""

    # screener sections
    new = screen[screen.new_today] if not screen.empty else screen
    sections = ""
    for mkt in ("NGX", "NASDAQ"):
        sections += f"""
<h3>{mkt}</h3>
<div class="grid2">
 <div><h4>Strongest BUY signals</h4><table class="t">
  {SCREEN_HEAD}
  {_screen_rows(top(screen, mkt, 'BUY', top_n))}</table></div>
 <div><h4>Strongest SELL signals</h4><table class="t">
  {SCREEN_HEAD}
  {_screen_rows(top(screen, mkt, 'SELL', top_n))}</table></div>
</div>"""
    full = ""
    if not screen.empty:
        full = _screen_rows(screen.sort_values(["market", "score"], ascending=[True, False]))
    short_note = (f"<p class='small muted'>Not enough history yet for: "
                  f"{html.escape(', '.join(too_short[:60]))}"
                  f"{' …' if len(too_short) > 60 else ''}</p>") if too_short else ""

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Portfolio & signals · {now}</title>
<style>
:root{{--page:#f9f9f9;--surface:#fff;--ink:#191919;--ink2:#666;--grid:#e6e6e6;
  --bar:#257de0;--up:#006c10;--down:#c62828;--buy:#0aac23;--sell:#dc3c3d;--hold:#8a8a8a}}
@media (prefers-color-scheme:dark){{:root{{--page:#0b0b0b;--surface:#191919;--ink:#efefef;
  --ink2:#9c9c9c;--grid:#2e2e2e;--bar:#338ced;--up:#0aac23;--down:#eb6263;--hold:#6b6b6b}}}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--page);color:var(--ink);font:15px/1.45 Arial,Helvetica,sans-serif}}
main{{max-width:1100px;margin:0 auto;padding:16px}}
h1{{font-size:22px;margin:4px 0}} h2{{font-size:18px;margin:28px 0 8px}}
h3{{font-size:16px;margin:18px 0 4px}} h4{{font-size:14px;margin:8px 0;color:var(--ink2)}}
.card{{background:var(--surface);border-radius:12px;padding:14px 16px;margin:12px 0}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}}
.tile{{background:var(--surface);border-radius:12px;padding:14px 16px}}
.label{{color:var(--ink2);font-size:13px}} .hero{{font-size:26px;font-weight:700;margin-top:2px}}
.muted{{color:var(--ink2)}} .small{{font-size:12px}}
.up{{color:var(--up)}} .down{{color:var(--down)}}
.badge{{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:700;color:#fff;white-space:nowrap}}
.badge.buy{{background:var(--buy)}} .badge.sell{{background:var(--sell)}}
.badge.hold{{background:var(--hold)}} .badge.na{{background:transparent;color:var(--ink2);border:1px solid var(--grid)}}
.scroll{{overflow-x:auto}}
table.t{{width:100%;border-collapse:collapse;font-size:14px}}
.t th{{text-align:left;font-size:12px;color:var(--ink2);font-weight:400;border-bottom:1px solid var(--grid);padding:6px}}
.t td{{border-bottom:1px solid var(--grid);padding:8px 6px;vertical-align:top}}
.num{{text-align:right;white-space:nowrap}}
.grid2{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:16px}}
.holds{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:12px;margin:12px 0}}
.holding{{background:var(--surface);border-radius:12px;padding:12px 14px}}
.hold-top,.hold-mid{{display:flex;justify-content:space-between;align-items:center;gap:8px}}
.hold-mid{{font-size:17px;font-weight:700;margin:6px 0 4px}}
.bar-row{{display:grid;grid-template-columns:90px 1fr 52px;align-items:center;gap:8px;padding:5px 0;position:relative;cursor:default}}
.bar-name{{font-size:13px}} .bar-val{{font-size:13px;text-align:right}}
.bar-track{{height:14px}}
.bar{{display:block;height:14px;background:var(--bar);border-radius:0 4px 4px 0;min-width:2px}}
.bar-row:hover .bar,.bar-row:focus .bar{{filter:brightness(1.12)}}
#tip{{position:fixed;pointer-events:none;background:var(--ink);color:var(--surface);font-size:12px;
  padding:6px 8px;border-radius:6px;display:none;z-index:9}}
details summary{{cursor:pointer;color:var(--ink2);margin:12px 0}}
footer{{margin:30px 0 10px;font-size:12px;color:var(--ink2)}}
</style></head><body><main>

<h2 style="margin-top:4px">Your portfolio</h2>
{tiles}
<div class="card"><h4 style="margin-top:0">Share of portfolio</h4>{bars or '<p class="muted">No holdings.</p>'}</div>
<div class="holds">{hrows or '<p class="muted">No holdings.</p>'}</div>

{extra_html}

{ext_html}

<h2>Most traded bullish stocks on NASDAQ</h2>
<div class="card scroll"><p class="small muted" style="margin-top:0">Today's busiest NASDAQ stocks
(companies over $2 billion) that currently have a BUY signal, ranked by shares traded.
"× avg" compares today's trading with the usual day — above 1.0× means unusually busy.</p>
<table class="t">{ACTIVE_HEAD}
{_active_rows(active_bull)}</table></div>

<h2>Screener</h2>
<div class="card"><h4 style="margin-top:0">New signals today ({len(new)})</h4>
<table class="t">{SCREEN_HEAD}
{_screen_rows(new)}</table></div>
<div class="card scroll">{sections}
<details><summary>All {len(screen)} screened stocks</summary>
<table class="t">{SCREEN_HEAD}
{full}</table></details>
{short_note}</div>


</main><div id="tip"></div>
<script>
const tip=document.getElementById('tip');
document.querySelectorAll('[data-tip]').forEach(el=>{{
  const show=e=>{{tip.textContent=el.dataset.tip;tip.style.display='block';
    const r=el.getBoundingClientRect();
    tip.style.left=Math.min(window.innerWidth-tip.offsetWidth-8,(e&&e.clientX?e.clientX:r.left)+12)+'px';
    tip.style.top=(r.top-tip.offsetHeight-6)+'px';}};
  el.addEventListener('mousemove',show);el.addEventListener('focus',()=>show());
  el.addEventListener('touchstart',e=>show(e.touches[0]),{{passive:true}});
  el.addEventListener('mouseleave',()=>tip.style.display='none');
  el.addEventListener('blur',()=>tip.style.display='none');
}});
</script></body></html>"""


def write_dashboard(html_text: str, path: str | None = None) -> str:
    path = path or os.path.join(HERE, "output", "dashboard.html")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html_text)
    return path


if __name__ == "__main__":
    import data_sources as ds
    from screener import load_config, run_screener
    cfg = load_config()
    port = load_portfolio()
    ngx = ds.ngx_closes()
    us_syms = sorted(set(cfg.get("nasdaq_watchlist", [])) |
                     set(port[port.market == "NASDAQ"].symbol))
    us = ds.yahoo_closes(us_syms)
    screen, short = run_screener(cfg, ngx, us)
    hold, totals = value_portfolio(port, ngx, us, ds.usd_ngn_rate())
    print("Saved:", write_dashboard(build_html(hold, totals, screen, short,
                                               cfg.get("top_n", 5))))
