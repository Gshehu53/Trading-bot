"""Where prices come from.

NASDAQ / US : Yahoo Finance via yfinance (free, full history).
NGX         : NGN Market API (https://ngnmarket.com).
   - Free plan: today's price for every NGX stock in one call. The toolkit saves
     it each day to data/ngx_history.csv, so history builds up over time
     (signals need about 60 trading days).
   - Hobby plan (paid): full daily history per stock - set
     "ngx_history_source": "chart" in config.json.
   - Either way you can seed history now by dropping CSV files (Date, Close)
     into data/ngx_seed/, named like DANGCEM.csv. NGX's Data Portal
     ("Equity Level 1 Historical") or your broker can export these.
"""
import glob
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
NGX_HIST = os.path.join(DATA, "ngx_history.csv")
NGX_SEED = os.path.join(DATA, "ngx_seed")
NGN_API = "https://api.ngnmarket.com/v1"
LAGOS = ZoneInfo("Africa/Lagos")


# ------------------------------------------------------------ Yahoo -----

def yahoo_closes(tickers: list[str], period: str = "2y") -> dict[str, pd.Series]:
    if not tickers:
        return {}
    import yfinance as yf
    df = yf.download(tickers, period=period, interval="1d", auto_adjust=True,
                     progress=False, group_by="ticker", threads=True)
    out = {}
    for t in tickers:
        try:
            if isinstance(df.columns, pd.MultiIndex):
                lvl0 = df.columns.get_level_values(0)
                s = df[t]["Close"] if t in lvl0 else df["Close"][t]
            else:
                s = df["Close"]
            s = s.dropna()
            s.index = pd.to_datetime(s.index).tz_localize(None)
            if len(s):
                out[t] = s
        except Exception:
            pass
    return out


def yahoo_history(tickers: list[str], period: str = "1y"):
    """Closes and volumes for US tickers: ({sym: close series}, {sym: volume series})."""
    closes, vols = {}, {}
    if not tickers:
        return closes, vols
    import yfinance as yf
    df = yf.download(tickers, period=period, interval="1d", auto_adjust=True,
                     progress=False, group_by="ticker", threads=True)
    for t in tickers:
        try:
            if isinstance(df.columns, pd.MultiIndex):
                lvl0 = df.columns.get_level_values(0)
                sub = df[t] if t in lvl0 else df.xs(t, axis=1, level=1)
            else:
                sub = df
            sub = sub.dropna(subset=["Close"])
            sub.index = pd.to_datetime(sub.index).tz_localize(None)
            if len(sub):
                closes[t], vols[t] = sub["Close"], sub["Volume"]
        except Exception:
            pass
    return closes, vols


def most_active_nasdaq(count: int = 50, min_market_cap: float = 2e9) -> list[dict]:
    """Today's most traded NASDAQ stocks (by shares traded), larger companies only."""
    import yfinance as yf
    from yfinance import EquityQuery as Q
    query = Q("and", [
        Q("is-in", ["exchange", "NMS", "NGM", "NCM"]),
        Q("gt", ["intradaymarketcap", min_market_cap]),
        Q("eq", ["region", "us"]),
    ])
    res = yf.screen(query, sortField="dayvolume", sortAsc=False, size=count)
    out = []
    for q in (res or {}).get("quotes", []):
        if q.get("symbol"):
            out.append({"symbol": q["symbol"],
                        "name": q.get("shortName") or q.get("longName") or "",
                        "volume": q.get("regularMarketVolume"),
                        "avg_volume": q.get("averageDailyVolume3Month")})
    return out


def usd_ngn_rate() -> float | None:
    try:
        s = yahoo_closes(["USDNGN=X"], "1mo").get("USDNGN=X")
        return float(s.iloc[-1]) if s is not None else None
    except Exception:
        return None


# ------------------------------------------------------- NGN Market -----

def _pick(d: dict, *keys):
    for k in keys:
        v = d.get(k)
        if v not in (None, ""):
            return v
    return None


def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _items(j):
    """Find the list of records whatever the nesting (data / data.data / ...)."""
    if isinstance(j, list):
        return j
    if isinstance(j, dict):
        for k in ("data", "companies", "results", "items", "prices"):
            if k in j:
                found = _items(j[k])
                if found is not None:
                    return found
    return None


def ngx_snapshot(api_key: str) -> pd.DataFrame:
    """Today's prices for all NGX equities (free plan)."""
    headers = {"Authorization": f"Bearer {api_key}"}
    rows, page, limit = [], 1, 100
    while page <= 10:
        r = requests.get(f"{NGN_API}/companies", headers=headers,
                         params={"limit": limit, "page": page}, timeout=30)
        r.raise_for_status()
        items = _items(r.json()) or []
        for it in items:
            sym = _pick(it, "symbol", "ticker")
            px = _num(_pick(it, "price", "current_price", "todays_close", "close"))
            if not sym or px is None:
                continue
            ts = _pick(it, "last_updated", "date", "updated_at")
            day = pd.to_datetime(ts, errors="coerce", utc=True) if ts else pd.NaT
            day = (day.tz_convert(LAGOS) if pd.notna(day)
                   else pd.Timestamp(datetime.now(LAGOS)))
            rows.append({
                "date": day.date().isoformat(), "symbol": str(sym).upper(),
                "name": _pick(it, "name", "company_name") or "",
                "sector": _pick(it, "sector") or "",
                "close": px,
                "volume": _num(_pick(it, "volume", "todays_volume")) or 0,
                "market_cap": _num(_pick(it, "market_cap", "marketcap")) or 0,
            })
        if len(items) < limit:
            break
        page += 1
    return pd.DataFrame(rows)


def save_ngx_snapshot(snap: pd.DataFrame) -> int:
    """Append today's snapshot to the history file. Returns rows stored."""
    if snap.empty:
        return 0
    os.makedirs(DATA, exist_ok=True)
    hist = pd.read_csv(NGX_HIST) if os.path.exists(NGX_HIST) else pd.DataFrame()
    allp = pd.concat([hist, snap], ignore_index=True)
    allp = allp.drop_duplicates(["date", "symbol"], keep="last")
    allp.sort_values(["symbol", "date"]).to_csv(NGX_HIST, index=False)
    return len(snap)


def ngx_chart(symbol: str, api_key: str, period: str = "1y") -> pd.Series | None:
    """Daily history for one NGX stock (Hobby plan or above)."""
    r = requests.get(f"{NGN_API}/companies/{symbol}/chart",
                     headers={"Authorization": f"Bearer {api_key}"},
                     params={"period": period, "format": "ohlcv"}, timeout=30)
    if r.status_code != 200:
        return None
    rows = _items(r.json()) or []
    pts = {}
    for row in rows:
        if isinstance(row, list) and len(row) >= 5:      # [ts, o, h, l, c, v]
            ts, close = row[0], row[4]
        elif isinstance(row, dict):
            ts, close = _pick(row, "timestamp", "date"), _pick(row, "close")
        else:
            continue
        unit = "ms" if isinstance(ts, (int, float)) and ts > 1e11 else None
        d = pd.to_datetime(ts, unit=unit, errors="coerce") if unit else \
            pd.to_datetime(ts, errors="coerce")
        if pd.notna(d) and _num(close) is not None:
            pts[d.normalize().tz_localize(None) if d.tzinfo else d.normalize()] = _num(close)
    return pd.Series(pts).sort_index() if pts else None


# ----------------------------------------------------- local history ----

def load_price_csv(path: str) -> pd.Series:
    df = pd.read_csv(path)
    cols = {c.lower().strip(): c for c in df.columns}
    if "date" not in cols or "close" not in cols:
        raise ValueError(f"{path}: needs Date and Close columns")
    d = pd.to_datetime(df[cols["date"]], errors="coerce")
    c = pd.to_numeric(df[cols["close"]].astype(str).str.replace(",", ""),
                      errors="coerce")
    s = pd.Series(c.values, index=d).dropna()
    s = s[s.index.notna()]
    return s[~s.index.duplicated(keep="last")].sort_index()


def ngx_closes(symbols: list[str] | None = None) -> dict[str, pd.Series]:
    """Seed CSVs + saved daily snapshots, merged per symbol."""
    out: dict[str, pd.Series] = {}
    for f in glob.glob(os.path.join(NGX_SEED, "*.csv")):
        sym = os.path.splitext(os.path.basename(f))[0].upper()
        try:
            out[sym] = load_price_csv(f)
        except Exception as e:
            print(f"  seed file skipped ({f}): {e}")
    if os.path.exists(NGX_HIST):
        h = pd.read_csv(NGX_HIST, parse_dates=["date"])
        for sym, g in h.groupby("symbol"):
            s = pd.Series(g["close"].values, index=g["date"])
            out[sym] = (pd.concat([out[sym], s]) if sym in out else s)
    for sym, s in out.items():
        out[sym] = s[~s.index.duplicated(keep="last")].sort_index()
    if symbols is not None:
        out = {k: v for k, v in out.items() if k in symbols}
    return out


def ngx_avg_volume(days: int = 20) -> dict[str, float]:
    if not os.path.exists(NGX_HIST):
        return {}
    h = pd.read_csv(NGX_HIST).sort_values("date")
    return h.groupby("symbol")["volume"].apply(lambda v: v.tail(days).mean()).to_dict()
