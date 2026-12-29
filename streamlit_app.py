"""Website version of the dashboard (hosted free on Streamlit Community Cloud).

Opens on any phone or computer - no laptop needs to be on. Prices are fetched
live when the page loads (refreshed at most every 15 minutes). NGX history comes
from data/ngx_history.csv, which the GitHub schedule updates every weekday.
Educational tool only - not financial advice.
"""
import os

import pandas as pd
import streamlit as st

st.set_page_config(page_title="My portfolio & signals", page_icon="📈", layout="wide")

import data_sources as ds
import extended_hours as eh
import extras
import money_bot
from dashboard import build_html, load_portfolio, value_portfolio
from screener import load_config, most_traded_bullish, run_screener

LAGOS = "Africa/Lagos"


def _secret(name: str) -> str | None:
    try:
        return st.secrets.get(name) or os.getenv(name)
    except Exception:
        return os.getenv(name)


def _add_live_ngx(ngx: dict, key: str | None) -> dict:
    """Add today's NGX prices (not saved - the nightly schedule saves them)."""
    if not key:
        return ngx
    try:
        snap = ds.ngx_snapshot(key)
    except Exception:
        return ngx
    for r in snap.itertuples():
        s = ngx.get(r.symbol, pd.Series(dtype=float))
        s = pd.concat([s, pd.Series([r.close], index=[pd.Timestamp(r.date)])])
        ngx[r.symbol] = s[~s.index.duplicated(keep="last")].sort_index()
    return ngx


@st.cache_data(ttl=900, show_spinner="Fetching the latest prices…")
def build_page() -> tuple[str, pd.Timestamp]:
    cfg, port = load_config(), load_portfolio()
    ngx = _add_live_ngx(ds.ngx_closes(), _secret("NGNMARKET_API_KEY"))
    us_held = list(port[port.market != "NGX"].symbol)
    us = ds.yahoo_closes(sorted(set(cfg.get("nasdaq_watchlist", [])) | set(us_held)))
    fx = ds.usd_ngn_rate()
    screen, short = run_screener(cfg, ngx, us)
    hold, totals = value_portfolio(port, ngx, us, fx)
    try:
        actives = ds.most_active_nasdaq(50)
        a_closes, a_vols = ds.yahoo_history([a["symbol"] for a in actives])
        active_bull = most_traded_bullish(actives, a_closes, a_vols, 10)
    except Exception:
        active_bull = None
    try:
        ext = eh.portfolio_extended(port, eh.intraday_bars(us_held), fx)
    except Exception:
        ext = None
    try:
        ex = extras.build_extras(cfg, port, hold, ngx, us, screen)["html"]
    except Exception:
        ex = ""
    page = build_html(hold, totals, screen, short, cfg.get("top_n", 5), active_bull, ext, ex)
    return page, pd.Timestamp.now(tz=LAGOS)


@st.cache_data(ttl=60, show_spinner=False)
def ready_cash(_token: str | None) -> dict | None:
    return money_bot.read_cash(_token)


cash = None
try:
    cash = ready_cash(_secret("MONEY_TOKEN"))
    if cash and cash["old"]:
        st.info("💰 Money bot has started a new month. Open Money bot once to refresh what is ready to invest.")
        cash = None
    elif cash:
        with st.container(border=True):
            st.metric("💰 Ready to invest, from Money bot", f"₦{cash['total']:,.0f}")
            st.caption(" · ".join(money_bot.details(cash) or ["Everything received so far is spent or set aside"])
                       + f" · updated {pd.Timestamp(cash['updated']):%a %d %b, %I:%M %p}")
except Exception:
    st.warning("💰 Money bot could not be read. If you added MONEY_TOKEN to Secrets, check that it is right and has not expired.")

with st.expander("🧮 Position-size calculator — how many shares to buy?"):
    st.caption("Decide how much you're willing to lose if the trade goes wrong, "
               "and where you'd sell. This tells you how many shares keep the loss within that amount.")
    c1, c2 = st.columns(2)
    cur = c1.radio("Market", ["NGX (₦)", "NASDAQ ($)"], horizontal=True)
    sym = "₦" if cur.startswith("NGX") else "$"
    risk_amt = c2.number_input(f"Most you're willing to lose ({sym})", min_value=0.0,
                               value=20000.0 if sym == "₦" else 50.0, step=1000.0 if sym == "₦" else 10.0)
    c3, c4 = st.columns(2)
    entry = c3.number_input(f"Buy price ({sym})", min_value=0.0, value=700.0 if sym == "₦" else 150.0)
    stop_pct = c4.number_input("Stop-loss (% below buy price)", min_value=1.0, max_value=90.0, value=10.0, step=1.0)
    stop_price = entry * (1 - stop_pct / 100)
    per_share = entry - stop_price
    if per_share > 0:
        shares = int(risk_amt // per_share)
        st.markdown(f"**Buy at most {shares:,} shares** (costs {sym}{shares * entry:,.0f}). "
                    f"If it falls to your stop at {sym}{stop_price:,.2f}, you'd lose about "
                    f"{sym}{shares * per_share:,.0f}.")
        if cash and sym == "₦" and entry > 0 and shares * entry > cash["total"]:
            st.markdown(f"That is more than you have ready. ₦{cash['total']:,.0f} covers "
                        f"**{int(cash['total'] // entry):,} shares** at this price.")

left, right = st.columns([5, 1])
if right.button("🔄 Refresh", use_container_width=True):
    build_page.clear()
page, at = build_page()
left.caption(f"Prices as of {at:%a %d %b, %I:%M %p} Lagos time · updates every 15 minutes")
if hasattr(st, "iframe"):
    st.iframe(page, height="content")
else:  # older Streamlit
    import streamlit.components.v1 as components
    components.html(page, height=3400, scrolling=True)
