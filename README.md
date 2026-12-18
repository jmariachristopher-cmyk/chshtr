# NSE Intraday Screener (Streamlit + Upstox)

Scans **NIFTY 200** on **NSE** with these conditions:

| # | Condition | Implementation |
|---|-----------|----------------|
| 1 | Price > Previous High | LTP > previous session's daily high |
| 2 | Price < High Price (15 Min) | LTP < high of the latest 15-min candle |
| 3 | Price %Change ≥ 1.00 | (LTP / prev close − 1) × 100 |
| 4 | High Price > Resistance 3 (Camarilla) | Day high > `C + (H−L)×1.1/4` of previous day |
| 5 | Price 1000–5000 | LTP in range |
| 6 | Price > EMA(20, 15 Min) | EMA of 15-min closes |
| 7 | RSI(14) 60–80 | Wilder RSI (Daily by default; switch to 15 Min in sidebar) |

All thresholds are adjustable in the sidebar.

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # add token (optional)
streamlit run app.py
```

## Upstox access token
Create an app at https://account.upstox.com/developer/apps, then generate an access token
(the normal login token expires daily ~3:30 AM; Upstox's read-only *Analytics token* lasts longer).
Paste it in the sidebar, or set `UPSTOX_ACCESS_TOKEN` / `.streamlit/secrets.toml`.
**Never commit your token.**

## Deploy (Streamlit Community Cloud)
Push to GitHub → share.streamlit.io → select repo, `app.py` → add `UPSTOX_ACCESS_TOKEN` under *Secrets*.

## Notes
- Data: Upstox V3 historical + intraday candle APIs (15-min and daily). ~3 calls per stock;
  requests are throttled (default 8/sec) to stay inside Upstox rate limits. Full scan ≈ 1–2 min.
- Universe: NIFTY 200 list is fetched from NSE and mapped to Upstox instrument keys via ISIN.
  If NSE blocks the download, place the CSV at `data/nifty200.csv` (columns: `Symbol`, `ISIN Code`).
- Outside market hours the screener uses the latest completed session.
- Educational tool, not investment advice.
