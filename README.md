# Kishore Correlated Pairs Scanner

A research prototype for Binance Spot pair discovery, rolling correlation, relative-strength divergence alerts, and a basic backtest dashboard.

## Run locally
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

## Deploy (Streamlit Community Cloud, works from a phone)
1. Push this repo to GitHub.
2. On share.streamlit.io choose the repo, branch `main`, main file `app.py`.
3. Deploy. No API keys or secrets are needed (public market data only).

## Data
- History: Binance Vision monthly Spot kline archives (`data.binance.vision`), last 3 completed months.
- Spot archives from 2025-01-01 use **microsecond** timestamps (older files and REST use milliseconds). The loader normalises both.
- The newest data, including months whose archive is not published yet, is paged from Spot REST `/api/v3/klines` starting where the archive ends, so there is no gap between the two sources.
- REST hosts are tried in order: `data-api.binance.vision` (market-data-only, not geo-blocked), then `api.binance.com` and `api1-3`. `api.binance.com` alone returns HTTP 451 on US-hosted servers.
- Symbols come from `/api/v3/exchangeInfo`, ranked by 24h quote volume. Stablecoin/fiat bases (USDC, FDUSD, TUSD, EUR, ...) and leveraged tokens are excluded.
- The still-forming candle is dropped by time. If a series has a gap larger than 3 candles, only the newest continuous segment is used, and the app lists this under "Data notes".
- Per-symbol failures (bad zip, network error) are skipped and reported instead of crashing the scan. Results are cached for 5 minutes.
- Gold-backed tokens are included only if Binance lists them as active USDT Spot pairs and they rank within the selected top-N universe. The app does not assume `XAUUSDT` or `XAUGUSDT` exist.

## Important limitations
1. Correlation is rolling and can change quickly. A high historical correlation is not a guarantee.
2. Current scanner signals are relative-strength divergence observations, not calibrated entry signals.
3. The demo backtest is a separate, deliberately simple 20-bar breakout + ATR stop model run on the lagging leg of the selected pair. It is NOT a validated backtest of the divergence signal. Position size is capped at available cash (no leverage); SHORT trades are simulated although spot cannot short. Replace this with a fully specified pair-trading entry/exit model before relying on results.
4. Backtest sample is the last three completed monthly archives plus recent REST candles; it is not a long historical multi-year dataset.
5. Fees are modeled as a fraction per side; slippage, funding, taxes, and exchange execution effects are not modeled.
6. No orders are placed. Paper/research use only.

## Suggested next improvements
- Add a true pair-spread strategy with rolling hedge ratio (OLS/Kalman), z-score entries/exits, and cointegration tests.
- Download and cache multi-year Vision data (daily archives for the current month, on-disk cache).
- Add walk-forward / out-of-sample testing, slippage, and portfolio-level risk limits.
- Add alert delivery (Telegram/email) only after signal rules are validated.
