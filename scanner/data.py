"""Market data loader: Binance Spot Vision monthly archives + Spot REST gap fill.

Key facts this module is built around:
* Vision spot archives have NO header row and, from 2025-01-01 onwards, use
  MICROSECOND timestamps (older files and the REST API use milliseconds).
* The monthly archive for a month is published only after the month ends
  (often a few days into the next month), so the newest data must come from REST.
* api.binance.com is geo-blocked in some regions (HTTP 451, e.g. US cloud hosts),
  so market-data-only hosts are tried first and the rest are used as fallbacks.
"""
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API_HOSTS = [
    "https://data-api.binance.vision",   # market-data-only host, not geo-blocked
    "https://api.binance.com",
    "https://api1.binance.com",
    "https://api2.binance.com",
    "https://api3.binance.com",
]
VISION = "https://data.binance.vision/data/spot/monthly/klines"

INTERVAL_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
               "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}
COLS = ["time", "open", "high", "low", "close", "volume"]

# Pegged / fiat bases are useless for correlation-divergence scanning.
EXCLUDED_BASES = {
    "USDT", "USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "USDE", "USD1", "USDS",
    "PYUSD", "RLUSD", "BFUSD", "XUSD", "UST", "EUR", "EURI", "AEUR", "GBP", "TRY",
    "BRL", "ARS", "MXN", "COP", "CZK", "PLN", "RON", "UAH", "ZAR", "JPY", "AUD",
}

_working_host = {"url": None}


def _session():
    s = requests.Session()
    retry = Retry(total=3, backoff_factor=0.6, status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=("GET",))
    s.mount("https://", HTTPAdapter(max_retries=retry, pool_maxsize=16))
    s.headers.update({"User-Agent": "kishore-correlated-pairs-scanner/1.0"})
    return s


def _api_get(session, path, params=None, timeout=20):
    """GET a Spot REST path, falling back across Binance hosts (geo-block / outage)."""
    hosts = API_HOSTS[:]
    if _working_host["url"] in hosts:                 # try the last good host first
        hosts.remove(_working_host["url"])
        hosts.insert(0, _working_host["url"])
    last_err = None
    for host in hosts:
        try:
            r = session.get(f"{host}{path}", params=params, timeout=timeout)
            if r.status_code in (403, 418, 429, 451):  # blocked / rate limited -> next host
                last_err = RuntimeError(f"{host} returned HTTP {r.status_code}")
                continue
            r.raise_for_status()
            _working_host["url"] = host
            return r.json()
        except (requests.RequestException, ValueError) as e:
            last_err = e
    raise RuntimeError(f"All Binance API hosts failed for {path}: {last_err}")


def get_symbols(top_n=20, session=None):
    """Active USDT spot pairs ranked by 24h quote volume (BTC/ETH first).
    Skips stablecoin/fiat bases and leveraged tokens (by Binance permission flag)."""
    session = session or _session()
    info = _api_get(session, "/api/v3/exchangeInfo")
    rows = []
    for s in info["symbols"]:
        perms = set(s.get("permissions", []))
        for ps in s.get("permissionSets", []):
            perms.update(ps)
        if (s.get("status") == "TRADING" and s.get("quoteAsset") == "USDT"
                and s.get("isSpotTradingAllowed", True)
                and s.get("baseAsset") not in EXCLUDED_BASES
                and "LEVERAGED" not in perms):
            rows.append(s["symbol"])
    tick = _api_get(session, "/api/v3/ticker/24hr")
    volumes = {x["symbol"]: float(x.get("quoteVolume") or 0) for x in tick}
    rows.sort(key=lambda x: volumes.get(x, 0), reverse=True)
    preferred = [x for x in ["BTCUSDT", "ETHUSDT"] if x in rows]
    return (preferred + [x for x in rows if x not in preferred])[:top_n]


def _normalize(raw):
    """Raw kline rows (Vision CSV or REST) -> DataFrame[time, open, high, low, close, volume].
    Handles: optional header row, millisecond AND microsecond timestamps."""
    raw = raw.iloc[:, :6].copy()
    raw.columns = ["open_time", "open", "high", "low", "close", "volume"]
    raw["open_time"] = pd.to_numeric(raw["open_time"], errors="coerce")
    raw = raw.dropna(subset=["open_time"])                  # drops a header row if present
    if raw.empty:
        return pd.DataFrame(columns=COLS)
    ot = raw["open_time"].astype("int64")
    ot = ot.where(ot < 10**14, ot // 1000)                  # microseconds -> milliseconds
    out = pd.DataFrame({"time": pd.to_datetime(ot, unit="ms", utc=True).dt.as_unit("ns")})
    for c in ["open", "high", "low", "close", "volume"]:
        out[c] = pd.to_numeric(raw[c], errors="coerce").values
    return out.dropna().reset_index(drop=True)


def _download_month(session, symbol, interval, year, month):
    """One Vision monthly archive. Returns (DataFrame, available_flag)."""
    url = f"{VISION}/{symbol}/{interval}/{symbol}-{interval}-{year}-{month:02d}.zip"
    resp = session.get(url, timeout=30)
    if resp.status_code in (403, 404):                      # not published (yet) / no such symbol
        return pd.DataFrame(columns=COLS), False
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
        name = z.namelist()[0]
        with z.open(name) as f:
            df = pd.read_csv(f, header=None)
    return _normalize(df), True


def _fetch_rest(session, symbol, interval, start_ms=None, max_pages=12):
    """Closed + forming candles from REST. With start_ms, pages forward until 'now'."""
    step = INTERVAL_MS[interval]
    frames, params = [], {"symbol": symbol, "interval": interval, "limit": 1000}
    for _ in range(max_pages if start_ms is not None else 1):
        if start_ms is not None:
            params["startTime"] = int(start_ms)
        rows = _api_get(session, "/api/v3/klines", params=params)
        if not rows:
            break
        frames.append(_normalize(pd.DataFrame(rows)))
        if start_ms is None or len(rows) < 1000:
            break
        last = int(rows[-1][0])
        last = last if last < 10**14 else last // 1000
        start_ms = last + step
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLS)


def _last_contiguous(df, interval, max_gap_candles=3):
    """Keep only the newest unbroken run. Returns (df, rows_dropped)."""
    if len(df) < 2:
        return df, 0
    limit = pd.Timedelta(milliseconds=INTERVAL_MS[interval] * max_gap_candles)
    breaks = df.index[df["time"].diff() > limit]
    if len(breaks) == 0:
        return df, 0
    cut = breaks[-1]
    return df.loc[cut:].reset_index(drop=True), int(cut)


def _load_symbol(symbol, interval, month_list, now):
    session = _session()
    notes, frames, missing = [], [], 0
    for yy, mm in month_list:
        try:
            d, ok = _download_month(session, symbol, interval, yy, mm)
        except (requests.RequestException, zipfile.BadZipFile, ValueError,
                pd.errors.ParserError, pd.errors.EmptyDataError) as e:
            notes.append(f"{symbol} {yy}-{mm:02d} archive failed ({type(e).__name__}); filled via REST if possible")
            missing += 1
            continue
        if ok and not d.empty:
            frames.append(d)
        else:
            missing += 1
    arch = (pd.concat(frames, ignore_index=True).sort_values("time")
            if frames else pd.DataFrame(columns=COLS))
    step_ms = INTERVAL_MS[interval]
    # Bridge from the end of the archive to "now" (also covers months not yet published).
    if arch.empty:
        live = _fetch_rest(session, symbol, interval, start_ms=None)
    else:
        last_ms = int(arch["time"].iloc[-1].timestamp() * 1000)
        live = _fetch_rest(session, symbol, interval, start_ms=last_ms + step_ms)
    df = pd.concat([arch, live], ignore_index=True)
    if df.empty:
        return None, notes
    df = df.drop_duplicates("time", keep="last").sort_values("time").reset_index(drop=True)
    # Drop the still-forming candle (by time, not blindly the last row).
    df = df[df["time"] + pd.Timedelta(milliseconds=step_ms) <= pd.Timestamp(now)].reset_index(drop=True)
    df, dropped = _last_contiguous(df, interval)
    if dropped:
        notes.append(f"{symbol}: data gap found, kept only the newest continuous segment ({len(df)} candles)")
    return (df if len(df) else None), notes


def load_market_data(timeframe="15m", top_n=20, months=3, max_workers=8):
    """Returns (market, warnings). market = {symbol: DataFrame[time, open, high, low, close, volume]}."""
    if timeframe not in INTERVAL_MS:
        raise ValueError(f"Unsupported timeframe: {timeframe}")
    session = _session()
    symbols = get_symbols(top_n, session)
    now = datetime.now(timezone.utc)
    month_list, y, m = [], now.year, now.month
    for _ in range(months):                                   # last N *completed* months, oldest first
        m -= 1
        if m == 0:
            m, y = 12, y - 1
        month_list.append((y, m))
    month_list.reverse()

    market, warnings = {}, []
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {s: ex.submit(_load_symbol, s, timeframe, month_list, now) for s in symbols}
        for s, fut in futures.items():
            try:
                df, notes = fut.result()
            except Exception as e:                            # one bad symbol must not kill the scan
                warnings.append(f"{s}: skipped ({type(e).__name__}: {e})")
                continue
            warnings.extend(notes)
            if df is not None:
                market[s] = df
    if not market:
        raise RuntimeError("No candle data downloaded. Check internet access to data.binance.vision "
                           "and the Binance API, and the selected timeframe.")
    return market, warnings
