"""Signal engine: four indicators vote, the total score gives BUY / SELL / HOLD.

  Trend      price above 50-day average = +1, below = -1
  Crossover  20-day average above 50-day = +1, below = -1
  RSI(14)    below 30 (oversold) = +1, above 70 (overbought) = -1
  MACD       MACD line above its signal line = +1, below = -1

  Score >= +2 -> BUY,  score <= -2 -> SELL,  otherwise HOLD.
Educational tool only - not financial advice.
"""
import pandas as pd

MIN_ROWS = 60  # need 50 days for the 50-day average plus a little runway


def add_indicators(close: pd.Series) -> pd.DataFrame:
    df = pd.DataFrame({"Close": close.astype(float)}).dropna()
    c = df["Close"]
    df["SMA20"] = c.rolling(20).mean()
    df["SMA50"] = c.rolling(50).mean()
    delta = c.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    df["RSI"] = 100 - 100 / (1 + gain / loss.replace(0, 1e-9))
    ema12 = c.ewm(span=12, adjust=False).mean()
    ema26 = c.ewm(span=26, adjust=False).mean()
    df["MACD"] = ema12 - ema26
    df["MACD_sig"] = df["MACD"].ewm(span=9, adjust=False).mean()

    def vote(up, dn):
        return up.astype(int) - dn.astype(int)

    df["v_trend"] = vote(c > df.SMA50, c < df.SMA50)
    df["v_cross"] = vote(df.SMA20 > df.SMA50, df.SMA20 < df.SMA50)
    df["v_rsi"] = vote(df.RSI < 30, df.RSI > 70)
    df["v_macd"] = vote(df.MACD > df.MACD_sig, df.MACD < df.MACD_sig)
    df["Score"] = df[["v_trend", "v_cross", "v_rsi", "v_macd"]].sum(axis=1)
    df["Signal"] = "HOLD"
    df.loc[df.Score >= 2, "Signal"] = "BUY"
    df.loc[df.Score <= -2, "Signal"] = "SELL"
    return df.dropna(subset=["SMA50"])


def summarise(symbol: str, market: str, close: pd.Series) -> dict | None:
    """One row of results for the latest day, or None if history is too short."""
    close = close.dropna()
    if len(close) < MIN_ROWS:
        return None
    df = add_indicators(close)
    last = df.iloc[-1]
    changed = df["Signal"] != df["Signal"].shift()
    since = df.index[changed][-1]
    return {
        "symbol": symbol, "market": market,
        "date": df.index[-1], "close": float(last.Close),
        "signal": last.Signal, "score": int(last.Score), "rsi": float(last.RSI),
        "chg_1d": float(close.iloc[-1] / close.iloc[-2] - 1),
        "chg_20d": float(close.iloc[-1] / close.iloc[-21] - 1),
        "signal_since": since,
        "new_today": bool(len(df) > 1 and changed.iloc[-1]),
        "reasons": reasons(last),
    }


def reasons(row) -> str:
    parts = [
        f"trend {'up' if row.v_trend > 0 else 'down'}",
        f"20/50 {'bullish' if row.v_cross > 0 else 'bearish'}",
        f"RSI {row.RSI:.0f}",
        f"MACD {'up' if row.v_macd > 0 else 'down'}",
    ]
    return ", ".join(parts)
