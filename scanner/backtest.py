import pandas as pd

def run_backtest(market, pair_label, timeframe, initial_cash=10000,
                 risk_fraction=0.005, reward_risk=3.0, fee=0.001, symbol=None):
    """Simple transparent demo: trend-following lagger catch-up.
    Entry: close crosses above prior 20-bar high for long, below prior 20-bar low for short.
    ATR(14) stop; fixed R multiple target. Same downloaded candles; no lookahead.
    Runs on `symbol` (the lagging leg when called from the app); falls back to the
    first symbol of `pair_label`. Position notional is capped at available cash
    (no leverage). SHORT trades are simulated only - spot cannot short.
    """
    symbol = symbol or pair_label.split(" / ")[0]
    df = market.get(symbol)
    if df is None or len(df) < 60:
        return {"trades": [], "equity": [], "metrics": {"Status":"Insufficient data"}}
    d = df.copy().reset_index(drop=True)
    d["prev_high"] = d["high"].rolling(20).max().shift(1)
    d["prev_low"] = d["low"].rolling(20).min().shift(1)
    prev_close = d["close"].shift(1)
    tr = pd.concat([d["high"]-d["low"], (d["high"]-prev_close).abs(),
                    (d["low"]-prev_close).abs()], axis=1).max(axis=1)
    d["atr"] = tr.rolling(14).mean()
    cash, equity, trades = float(initial_cash), [], []
    position = None
    peak = cash
    max_dd = 0.0
    for i in range(21, len(d)):
        row = d.iloc[i]
        if position:
            exit_price, reason = None, None
            if position["side"] == "LONG":
                if row["low"] <= position["sl"]:
                    exit_price, reason = position["sl"], "SL"
                elif row["high"] >= position["tp"]:
                    exit_price, reason = position["tp"], "TP"
            else:
                if row["high"] >= position["sl"]:
                    exit_price, reason = position["sl"], "SL"
                elif row["low"] <= position["tp"]:
                    exit_price, reason = position["tp"], "TP"
            if exit_price is not None:
                direction = 1 if position["side"] == "LONG" else -1
                gross = (exit_price-position["entry"]) * position["qty"] * direction
                fees = (position["entry"]+exit_price) * position["qty"] * fee
                pnl = gross-fees
                cash += pnl
                trades.append({"entry_time":position["time"],"exit_time":row["time"],
                    "side":position["side"],"entry":position["entry"],"exit":exit_price,
                    "pnl":round(pnl,2),"reason":reason})
                position = None
        if position is None and pd.notna(row["atr"]) and row["atr"] > 0:
            side = None
            if row["close"] > row["prev_high"]: side = "LONG"
            elif row["close"] < row["prev_low"]: side = "SHORT"
            if side:
                entry = float(row["close"])
                dist = float(row["atr"])
                sl = entry-dist if side == "LONG" else entry+dist
                tp = entry+dist*reward_risk if side == "LONG" else entry-dist*reward_risk
                risk_cash = max(0, cash*risk_fraction)
                qty = min(risk_cash/dist, cash/entry) if dist and cash > 0 else 0
                position = {"side":side,"entry":entry,"sl":sl,"tp":tp,
                            "qty":qty,"time":row["time"]}
        mark = cash
        if position:
            direction = 1 if position["side"] == "LONG" else -1
            mark += (float(row["close"])-position["entry"])*position["qty"]*direction
        peak = max(peak, mark)
        max_dd = max(max_dd, (peak-mark)/peak if peak else 0)
        equity.append({"time":row["time"],"equity":mark})
    if position:
        last = d.iloc[-1]
        direction = 1 if position["side"] == "LONG" else -1
        gross = (float(last["close"])-position["entry"])*position["qty"]*direction
        fees = (position["entry"]+float(last["close"]))*position["qty"]*fee
        pnl = gross-fees
        cash += pnl
        trades.append({"entry_time":position["time"],"exit_time":last["time"],
            "side":position["side"],"entry":position["entry"],"exit":float(last["close"]),
            "pnl":round(pnl,2),"reason":"End of sample"})
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [t["pnl"] for t in trades if t["pnl"] < 0]
    gross_profit, gross_loss = sum(wins), abs(sum(losses))
    metrics = {
        "Net P&L":f"{cash-initial_cash:,.2f} USDT",
        "Return":f"{(cash/initial_cash-1)*100:.2f}%",
        "Win rate":f"{len(wins)/len(trades)*100:.1f}%" if trades else "0.0%",
        "Profit factor":f"{gross_profit/gross_loss:.2f}" if gross_loss else ("∞" if gross_profit else "0.00"),
        "Max drawdown":f"{max_dd*100:.2f}%",
        "Trades":str(len(trades))
    }
    return {"trades":trades,"equity":equity,"metrics":metrics}
