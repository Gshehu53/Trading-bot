"""Screener: score every stock on your lists and rank them.

    python screener.py            # uses config.json, prints the ranking
Educational tool only - not financial advice.
"""
import json
import os

import pandas as pd

import data_sources as ds
from signals import summarise

HERE = os.path.dirname(os.path.abspath(__file__))


def load_config() -> dict:
    with open(os.path.join(HERE, "config.json")) as f:
        return json.load(f)


def ngx_symbols(cfg: dict, ngx_series: dict) -> list[str]:
    """'all' = every NGX stock with history and enough trading volume."""
    if cfg.get("ngx_universe", "all") != "all":
        return [s.upper() for s in cfg.get("ngx_watchlist", [])]
    vols = ds.ngx_avg_volume()
    floor = cfg.get("ngx_min_avg_volume", 0)
    keep = set(s.upper() for s in cfg.get("ngx_watchlist", []))
    return sorted(s for s in ngx_series
                  if s in keep or vols.get(s, floor) >= floor)


def run_screener(cfg: dict, ngx_series: dict, us_series: dict):
    rows, too_short = [], []
    for sym in ngx_symbols(cfg, ngx_series):
        r = summarise(sym, "NGX", ngx_series[sym]) if sym in ngx_series else None
        (rows.append(r) if r else too_short.append(sym))
    for sym in cfg.get("nasdaq_watchlist", []):
        r = summarise(sym, "NASDAQ", us_series[sym]) if sym in us_series else None
        (rows.append(r) if r else too_short.append(sym))
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(["market", "score", "chg_20d"],
                            ascending=[True, False, False]).reset_index(drop=True)
    return df, too_short


def top(df: pd.DataFrame, market: str, signal: str, n: int) -> pd.DataFrame:
    if df.empty:
        return df
    d = df[(df.market == market) & (df.signal == signal)]
    asc = signal == "SELL"
    return d.sort_values(["score", "chg_20d"], ascending=[asc, asc]).head(n)


if __name__ == "__main__":
    cfg = load_config()
    ngx = ds.ngx_closes()
    us = ds.yahoo_closes(cfg.get("nasdaq_watchlist", []))
    df, short = run_screener(cfg, ngx, us)
    print("Educational tool only - not financial advice.\n")
    if df.empty:
        print("No stocks with enough history yet.")
    else:
        cols = ["market", "symbol", "close", "signal", "score", "rsi",
                "chg_1d", "chg_20d", "signal_since"]
        out = df[cols].copy()
        out["chg_1d"] = (out.chg_1d * 100).round(1).astype(str) + "%"
        out["chg_20d"] = (out.chg_20d * 100).round(1).astype(str) + "%"
        out["rsi"] = out.rsi.round(0).astype(int)
        out["signal_since"] = pd.to_datetime(out.signal_since).dt.strftime("%d %b")
        print(out.to_string(index=False))
    if short:
        print(f"\nNot enough history yet (need ~60 trading days): {', '.join(short)}")


def most_traded_bullish(actives: list[dict], closes: dict, vols: dict, n: int = 10) -> pd.DataFrame:
    """Most-traded NASDAQ stocks today that currently have a BUY signal, busiest first."""
    rows = []
    for a in actives:
        sym = a["symbol"]
        r = summarise(sym, "NASDAQ", closes[sym]) if sym in closes else None
        if not r or r["signal"] != "BUY":
            continue
        v = vols.get(sym)
        vol = a.get("volume") or (float(v.iloc[-1]) if v is not None and len(v) else None)
        avg = a.get("avg_volume") or (float(v.tail(60).mean()) if v is not None and len(v) else None)
        r.update({"name": a.get("name", ""), "volume": vol,
                  "rel_volume": (vol / avg) if vol and avg else None,
                  "dollar_volume": (vol * r["close"]) if vol else None})
        rows.append(r)
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df.sort_values("volume", ascending=False).head(n).reset_index(drop=True)
