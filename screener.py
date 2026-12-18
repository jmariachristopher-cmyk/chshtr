"""Screener logic. Pure pandas, no network — easy to test."""
from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class Params:
    price_min: float = 1000.0
    price_max: float = 5000.0
    min_pct_change: float = 1.0
    ema_period: int = 20           # on 15-min closes
    rsi_period: int = 14
    rsi_min: float = 60.0
    rsi_max: float = 80.0
    rsi_timeframe: str = "Daily"   # "Daily" or "15 Min"


CONDITIONS = [
    "Price > Previous High",
    "Price < High (15 Min)",
    "%Change >= min",
    "Day High > Camarilla R3",
    "Price in range",
    "Price > EMA (15 Min)",
    "RSI in range",
]


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    d = s.diff()
    gain = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    loss = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + gain / loss.replace(0, np.nan))


def camarilla_r3(h: float, l: float, c: float) -> float:
    return c + (h - l) * 1.1 / 4


def build_daily(daily_hist: pd.DataFrame, m15: pd.DataFrame) -> pd.DataFrame:
    """Daily history + the current (or latest) session rebuilt from 15-min candles."""
    d = daily_hist.copy()
    d["date"] = d["ts"].dt.date
    m = m15.copy()
    m["date"] = m["ts"].dt.date
    sess_date = m["date"].max()
    s = m[m["date"] == sess_date]
    sess = pd.DataFrame(
        [{
            "ts": s["ts"].iloc[0], "date": sess_date,
            "open": s["open"].iloc[0], "high": s["high"].max(),
            "low": s["low"].min(), "close": s["close"].iloc[-1],
            "volume": s["volume"].sum(),
        }]
    )
    d = d[d["date"] < sess_date]
    return pd.concat([d, sess], ignore_index=True)


def evaluate(symbol: str, daily_hist: pd.DataFrame, m15: pd.DataFrame, p: Params):
    if daily_hist is None or m15 is None or daily_hist.empty or m15.empty:
        return None
    daily_hist = daily_hist.copy()
    m15 = m15.copy()
    daily_hist["ts"] = pd.to_datetime(daily_hist["ts"], utc=True).dt.tz_convert("Asia/Kolkata")
    m15["ts"] = pd.to_datetime(m15["ts"], utc=True).dt.tz_convert("Asia/Kolkata")
    daily = build_daily(daily_hist, m15)
    if len(daily) < p.rsi_period + 2 or len(m15) < p.ema_period:
        return None

    ltp = float(m15["close"].iloc[-1])
    cur, prev = daily.iloc[-1], daily.iloc[-2]
    pct = (ltp / prev["close"] - 1) * 100
    high_15 = float(m15["high"].iloc[-1])
    day_high = float(cur["high"])
    r3 = camarilla_r3(prev["high"], prev["low"], prev["close"])
    ema_v = float(ema(m15["close"], p.ema_period).iloc[-1])
    rsi_src = daily["close"] if p.rsi_timeframe == "Daily" else m15["close"]
    rsi_v = float(rsi(rsi_src, p.rsi_period).iloc[-1])

    flags = [
        ltp > prev["high"],
        ltp < high_15,
        pct >= p.min_pct_change,
        day_high > r3,
        p.price_min <= ltp <= p.price_max,
        ltp > ema_v,
        p.rsi_min <= rsi_v <= p.rsi_max,
    ]
    row = {
        "Symbol": symbol, "LTP": round(ltp, 2), "%Chg": round(pct, 2),
        "Prev High": round(float(prev["high"]), 2), "15m High": round(high_15, 2),
        "Day High": round(day_high, 2), "Camarilla R3": round(r3, 2),
        f"EMA{p.ema_period} (15m)": round(ema_v, 2), f"RSI{p.rsi_period}": round(rsi_v, 2),
        "Passed": int(sum(flags)), "All Pass": all(flags),
    }
    row.update({name: bool(f) for name, f in zip(CONDITIONS, flags)})
    return row
