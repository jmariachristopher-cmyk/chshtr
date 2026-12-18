import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import pandas as pd
import streamlit as st

from screener import CONDITIONS, Params, evaluate
from upstox_client import UpstoxClient, build_universe, load_nifty200_list

st.set_page_config(page_title="NSE Screener (Upstox)", layout="wide")
st.title("📈 NSE Intraday Screener — NIFTY 200")

# ---------------- Sidebar ----------------
with st.sidebar:
    st.header("Upstox")
    default_token = os.getenv("UPSTOX_ACCESS_TOKEN") or st.secrets.get("UPSTOX_ACCESS_TOKEN", "")
    token = st.text_input("Access token", value=default_token, type="password")

    st.header("Conditions")
    price_min, price_max = st.slider("Price range (₹)", 0, 20000, (1000, 5000), step=50)
    min_pct = st.number_input("Price %Change ≥", value=1.0, step=0.25)
    ema_n = st.number_input("EMA period (15 min)", value=20, min_value=2)
    rsi_n = st.number_input("RSI period", value=14, min_value=2)
    rsi_lo, rsi_hi = st.slider("RSI range", 0, 100, (60, 80))
    rsi_tf = st.radio("RSI timeframe", ["Daily", "15 Min"], horizontal=True)

    st.header("Speed")
    workers = st.slider("Parallel workers", 1, 12, 6)
    per_sec = st.slider("Max requests / sec", 2, 20, 8)
    limit = st.number_input("Limit stocks (0 = all)", value=0, min_value=0)

params = Params(price_min, price_max, min_pct, int(ema_n), int(rsi_n), rsi_lo, rsi_hi, rsi_tf)

st.markdown(
    "**Exchange:** NSE · **Universe:** NIFTY 200  \n"
    f"Price > Previous High · Price < 15m High · %Chg ≥ {min_pct} · Day High > Camarilla R3 · "
    f"₹{price_min:,}–{price_max:,} · Price > EMA({ema_n}, 15m) · RSI({rsi_n}) {rsi_lo}–{rsi_hi} ({rsi_tf})"
)


@st.cache_data(ttl=24 * 3600, show_spinner="Loading NIFTY 200 universe…")
def get_universe() -> pd.DataFrame:
    return build_universe(load_nifty200_list())


def fetch_and_eval(client, sym, key):
    daily = client.candles_daily(key)
    m15 = client.candles_15m(key)
    return evaluate(sym, daily, m15, params)


if st.button("🔍 Run screener", type="primary"):
    if not token:
        st.error("Enter your Upstox access token in the sidebar.")
        st.stop()

    uni = get_universe()
    if limit:
        uni = uni.head(int(limit))
    client = UpstoxClient(token, per_sec=per_sec)

    rows, errors = [], []
    bar = st.progress(0.0, text="Starting…")
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_and_eval, client, r.trading_symbol, r.instrument_key): r.trading_symbol
                for r in uni.itertuples()}
        for i, f in enumerate(as_completed(futs), 1):
            try:
                res = f.result()
                if res:
                    rows.append(res)
            except PermissionError as e:
                st.error(str(e))
                st.stop()
            except Exception as e:  # keep going on per-symbol errors
                errors.append((futs[f], f"{type(e).__name__}: {e}"))
            bar.progress(i / len(futs), text=f"Scanned {i}/{len(futs)}")
    bar.empty()
    st.session_state["results"] = pd.DataFrame(rows)
    st.session_state["errors"] = errors
    st.session_state["time"] = datetime.now().strftime("%d %b %Y %H:%M:%S")

df = st.session_state.get("results")
if df is not None:
    st.caption(f"Last run: {st.session_state['time']} · scanned {len(df)} stocks")
    if df.empty:
        st.warning("No data returned. Check token / market hours.")
    else:
        hits = df[df["All Pass"]].sort_values("%Chg", ascending=False)
        st.subheader(f"✅ Matches ({len(hits)})")
        show_cols = [c for c in df.columns if c not in CONDITIONS + ["All Pass"]]
        st.dataframe(hits[show_cols], use_container_width=True, hide_index=True)

        with st.expander("Near misses (failed only 1 condition)"):
            near = df[df["Passed"] == len(CONDITIONS) - 1].copy()
            near["Failed"] = near[CONDITIONS].apply(
                lambda r: ", ".join(c for c in CONDITIONS if not r[c]), axis=1)
            st.dataframe(near[show_cols + ["Failed"]], use_container_width=True, hide_index=True)

        st.download_button("Download matches CSV", hits[show_cols].to_csv(index=False),
                           "screener_matches.csv", "text/csv")
    errs = st.session_state.get("errors")
    if errs:
        edf = pd.DataFrame(errs, columns=["Symbol", "Error"])
        st.error(f"{len(edf)} stocks failed. Most common errors:")
        summary = (edf.assign(Error=edf["Error"].str.replace(r"NSE_EQ%7C\w+", "<key>", regex=True))
                   .groupby("Error").size().reset_index(name="Count")
                   .sort_values("Count", ascending=False))
        st.dataframe(summary, use_container_width=True, hide_index=True)
        with st.expander("All errors"):
            st.dataframe(edf, use_container_width=True, hide_index=True)
