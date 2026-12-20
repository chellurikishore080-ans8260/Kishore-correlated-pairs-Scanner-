import pandas as pd
import streamlit as st

from scanner.backtest import run_backtest
from scanner.data import load_market_data
from scanner.engine import scan_pairs

st.set_page_config(page_title="Kishore Correlated Pairs Scanner", layout="wide")
st.title("Kishore Correlated Pairs Scanner")
st.caption("Binance Spot • 15m / 1H • Correlation & relative-strength signals • Paper only")


@st.cache_data(ttl=300, show_spinner=False)
def cached_load(timeframe, top_n):
    """5-minute cache so repeated clicks do not re-download every archive."""
    return load_market_data(timeframe=timeframe, top_n=top_n)


with st.sidebar:
    st.header("Scanner settings")
    timeframe = st.selectbox("Timeframe", ["15m", "1h"], index=0)
    lookback = st.slider("Correlation lookback (candles)", 30, 300, 96, 6)
    min_corr = st.slider("Minimum correlation", 0.50, 0.95, 0.70, 0.05)
    divergence = st.slider("Relative-strength divergence threshold (%)", 0.1, 5.0, 1.0, 0.1)
    top_n = st.slider("Number of pairs to scan", 5, 50, 20, 5)
    st.divider()
    st.header("Backtest settings")
    initial_cash = st.number_input("Initial capital (USDT)", min_value=100.0, value=10000.0, step=500.0)
    risk_pct = st.number_input("Risk per trade (%)", min_value=0.1, max_value=5.0, value=0.5, step=0.1)
    rr = st.number_input("Risk : Reward", min_value=0.5, max_value=10.0, value=3.0, step=0.5)
    fee_bps = st.number_input("Fee per side (bps)", min_value=0.0, max_value=50.0, value=10.0, step=1.0)

if st.button("Scan Binance Spot", type="primary"):
    with st.spinner("Loading candles and scanning eligible USDT pairs..."):
        try:
            market, warnings = cached_load(timeframe, top_n)
            signals, pairs = scan_pairs(
                market, lookback=lookback, min_corr=min_corr,
                divergence_pct=divergence
            )
            st.session_state["market"] = market
            st.session_state["signals"] = signals
            st.session_state["pairs"] = pairs
            st.session_state["warnings"] = warnings
            st.session_state["scanned_tf"] = timeframe
        except Exception as e:
            st.error(f"Scan failed: {e}")

if "signals" in st.session_state:
    signals = st.session_state["signals"]
    pairs = st.session_state["pairs"]
    scanned_tf = st.session_state.get("scanned_tf", timeframe)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Symbols loaded", len(st.session_state["market"]))
    c2.metric("Pairs checked", len(pairs))
    c3.metric("Confirmed signals", len(signals))
    c4.metric("Timeframe", scanned_tf)
    if st.session_state.get("warnings"):
        with st.expander(f"Data notes ({len(st.session_state['warnings'])})"):
            for w in st.session_state["warnings"]:
                st.write(f"• {w}")
    st.subheader("Confirmed signals")
    if signals:
        st.dataframe(pd.DataFrame(signals), width="stretch", hide_index=True)
        chosen = st.selectbox("Backtest signal pair", [s["pair"] for s in signals])
        if st.button("Backtest selected pair (lagging leg)"):
            lagger = next(s["lagger"] for s in signals if s["pair"] == chosen)
            result = run_backtest(
                st.session_state["market"], chosen, scanned_tf,
                initial_cash, risk_pct / 100, rr, fee_bps / 10000, symbol=lagger
            )
            if result["trades"]:
                st.subheader(f"Backtest — {lagger} (lagger of {chosen})")
                m = result["metrics"]
                cols = st.columns(len(m))
                for col, (label, value) in zip(cols, m.items()):
                    col.metric(label, value)
                st.dataframe(pd.DataFrame(result["trades"]), width="stretch")
                st.line_chart(pd.DataFrame(result["equity"]).set_index("time")["equity"])
            else:
                st.info("No completed trades for this pair in the downloaded sample.")
    else:
        st.info("No pair met the current conditions. Try a lower correlation threshold or wider divergence threshold.")
    st.subheader("Pairs checked")
    st.dataframe(pd.DataFrame(pairs), width="stretch", hide_index=True)

st.warning("Research prototype: correlation is not a guarantee of future co-movement. Validate out-of-sample before risking capital.")
