"""Thin Upstox REST client: candles (historical + intraday) and instrument master."""
import gzip
import io
import json
import os
import threading
import time
from datetime import date, timedelta
from urllib.parse import quote

import pandas as pd
import requests

BASE = "https://api.upstox.com"
INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
NIFTY200_URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty200list.csv"


class RateLimiter:
    """Simple shared limiter: at most `per_sec` requests per second across threads."""

    def __init__(self, per_sec: float = 8):
        self.interval = 1.0 / per_sec
        self.lock = threading.Lock()
        self.next_time = 0.0

    def wait(self):
        with self.lock:
            now = time.monotonic()
            if now < self.next_time:
                time.sleep(self.next_time - now)
                now = time.monotonic()
            self.next_time = now + self.interval


class UpstoxClient:
    def __init__(self, access_token: str, per_sec: float = 8):
        self.s = requests.Session()
        self.s.headers.update(
            {"Accept": "application/json", "Authorization": f"Bearer {access_token}"}
        )
        self.limiter = RateLimiter(per_sec)

    def _get(self, path: str, retries: int = 3):
        for attempt in range(retries):
            self.limiter.wait()
            r = self.s.get(BASE + path, timeout=20)
            if r.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code in (401,):
                raise PermissionError("Upstox token invalid/expired (401). Generate a fresh access token.")
            if not r.ok:
                raise RuntimeError(f"HTTP {r.status_code} for {path.split('?')[0]} -> {r.text[:300]}")
            try:
                return r.json()
            except ValueError:
                raise RuntimeError(f"Non-JSON response ({r.status_code}): {r.text[:200]}")
        raise RuntimeError("Upstox rate limit hit repeatedly (429)")

    @staticmethod
    def _to_df(payload: dict) -> pd.DataFrame:
        candles = (payload.get("data") or {}).get("candles") or []
        if not candles:
            return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])
        df = pd.DataFrame([c[:6] for c in candles],
                          columns=["ts", "open", "high", "low", "close", "volume"])
        df["ts"] = pd.to_datetime(df["ts"], utc=True).dt.tz_convert("Asia/Kolkata")
        return df.sort_values("ts").reset_index(drop=True)

    def historical(self, key: str, unit: str, interval: int, from_d: date, to_d: date) -> pd.DataFrame:
        """unit: minutes | hours | days"""
        path = (
            f"/v3/historical-candle/{quote(key, safe='')}/{unit}/{interval}/"
            f"{to_d.isoformat()}/{from_d.isoformat()}"
        )
        return self._to_df(self._get(path))

    def intraday(self, key: str, unit: str, interval: int) -> pd.DataFrame:
        path = f"/v3/historical-candle/intraday/{quote(key, safe='')}/{unit}/{interval}"
        try:
            return self._to_df(self._get(path))
        except RuntimeError as e:
            if "HTTP 401" in str(e):
                raise
            return pd.DataFrame()

    def candles_15m(self, key: str, lookback_days: int = 10) -> pd.DataFrame:
        today = date.today()
        hist = self.historical(key, "minutes", 15, today - timedelta(days=lookback_days), today)
        intra = self.intraday(key, "minutes", 15)
        frames = [f for f in (hist, intra) if f is not None and not f.empty]
        if not frames:
            return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])
        df = pd.concat(frames, ignore_index=True)
        df["ts"] = pd.to_datetime(df["ts"], utc=True).dt.tz_convert("Asia/Kolkata")
        return df.drop_duplicates("ts", keep="last").sort_values("ts").reset_index(drop=True)

    def candles_daily(self, key: str, lookback_days: int = 160) -> pd.DataFrame:
        today = date.today()
        return self.historical(key, "days", 1, today - timedelta(days=lookback_days), today)


# ---------- universe helpers (public endpoints, no token needed) ----------

def load_instruments() -> pd.DataFrame:
    """NSE cash-equity instruments with ISIN -> instrument_key mapping."""
    raw = requests.get(INSTRUMENTS_URL, timeout=60).content
    data = json.loads(gzip.GzipFile(fileobj=io.BytesIO(raw)).read())
    df = pd.DataFrame(data)
    df = df[(df["segment"] == "NSE_EQ") & (df["instrument_type"] == "EQ")]
    return df[["instrument_key", "trading_symbol", "isin", "name"]].reset_index(drop=True)


def load_nifty200_list(local_path: str = "data/nifty200.csv") -> pd.DataFrame:
    """Fetch the NIFTY 200 constituents from NSE; fall back to the local CSV."""
    df = None
    try:
        r = requests.get(NIFTY200_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
    except Exception:
        pass

    if df is not None:
        try:  # caching is optional - never let it break the app
            os.makedirs(os.path.dirname(local_path) or ".", exist_ok=True)
            df.to_csv(local_path, index=False)
        except OSError:
            pass
        return df

    if os.path.exists(local_path):
        return pd.read_csv(local_path)
    raise RuntimeError(
        "Could not download the NIFTY 200 list from NSE and no local copy found. "
        "Add data/nifty200.csv (columns: Symbol, ISIN Code) to the repo."
    )


def build_universe(constituents: pd.DataFrame) -> pd.DataFrame:
    """Join constituents (ISIN Code / Symbol columns) with Upstox instrument keys."""
    inst = load_instruments()
    cols = {c.strip().lower(): c for c in constituents.columns}
    isin_col = cols.get("isin code") or cols.get("isin")
    if isin_col:
        out = constituents.merge(inst, left_on=isin_col, right_on="isin", how="inner")
    else:
        sym_col = cols["symbol"]
        out = constituents.merge(inst, left_on=sym_col, right_on="trading_symbol", how="inner")
    return out[["trading_symbol", "instrument_key"]].drop_duplicates().reset_index(drop=True)
