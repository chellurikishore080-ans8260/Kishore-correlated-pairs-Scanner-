import pandas as pd


def scan_pairs(market, lookback=96, min_corr=0.70, divergence_pct=1.0):
    """Pairwise rolling correlation + relative performance divergence.
    Signal is a research alert, not a directional guarantee.
    """
    closes, rets = {}, {}
    for s, df in market.items():
        if len(df) >= lookback + 3:
            c = df.set_index("time")["close"]
            closes[s], rets[s] = c, c.pct_change()
    symbols = list(closes)
    signals, pair_rows = [], []
    for i, a in enumerate(symbols):
        for b in symbols[i + 1:]:
            joined = pd.concat([rets[a].rename("a"), rets[b].rename("b")], axis=1).dropna()
            if len(joined) < lookback + 2:
                continue
            # Correlation over the most recent `lookback` candle returns.
            corr = joined.tail(lookback).corr().iloc[0, 1]
            if pd.isna(corr):
                continue
            common = pd.concat([closes[a].rename("a"), closes[b].rename("b")], axis=1).dropna()
            if len(common) < lookback + 1:
                continue
            window = common.iloc[-(lookback + 1):]
            ra = (window["a"].iloc[-1] / window["a"].iloc[0] - 1) * 100
            rb = (window["b"].iloc[-1] / window["b"].iloc[0] - 1) * 100
            spread = ra - rb
            pair_rows.append({"pair": f"{a} / {b}", "correlation": round(float(corr), 3),
                              f"{a} return %": round(float(ra), 2),
                              f"{b} return %": round(float(rb), 2),
                              "relative divergence %": round(float(spread), 2)})
            # Positive correlation only: for negative correlation a large return gap is
            # expected, so "leader / lagger" would be meaningless.
            if corr >= min_corr and abs(spread) >= divergence_pct:
                leader, lagger = (a, b) if spread > 0 else (b, a)
                signals.append({"pair": f"{a} / {b}", "correlation": round(float(corr), 3),
                                "leader": leader, "lagger": lagger,
                                "divergence %": round(float(abs(spread)), 2),
                                "setup": "Relative-strength divergence",
                                "last candle UTC": str(common.index[-1])})
    pair_rows.sort(key=lambda x: abs(x["correlation"]), reverse=True)
    signals.sort(key=lambda x: x["divergence %"], reverse=True)
    return signals, pair_rows
