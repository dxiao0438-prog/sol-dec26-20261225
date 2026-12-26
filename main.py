"""Hourly Solana basket bot: beta-tilted buy-and-hold with a trend gate.

Scoring is net PnL over an unseen 72-hour window, long only, and a prize
needs beating an equal-weight buy-and-hold of the same universe.  With no
history before the window, the bot therefore starts close to that baseline
and only deviates where the deviation is cheap:

* Entry (first tradable bar): buy every symbol, weights tilted toward the
  higher-beta names (memes move more than SOL/WETH when the market rises,
  which is where a long-only bot can outrun an equal-weight basket),
  capped by the per-symbol weight cap, ~99% invested.
* Trend gate: every 12 bars, the median 12-hour return across the basket
  sets gross exposure -- full above -0.8%, 72% between -2.5% and -0.8%,
  40% below -2.5%.  Cutting exposure in a broad slide is the main defence;
  the thresholds are wide so ordinary noise does not churn the book
  (each round trip pays fee + slippage).
* Rebalance in two steps: sells go out on the rebalance bar, buys on the
  next bar, because a sell's proceeds cannot fund a buy in the same reply.
  A 1.5%-of-equity band keeps small drifts untraded.
* A small forced rotation late in the window guarantees the minimum-trade
  guardrail even in a perfectly flat market.

Deterministic: no clock, no environment, no randomness; ties break by
symbol name.  Prices are only ever compared as ratios within a symbol.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# Relative market beta per symbol (from the dev window's hourly volatility
# and co-movement); unknown symbols default to 1.0.  Weights use beta**1.5.
BETA = {
    "FARTCOIN": 1.40,
    "JITOSOL": 0.90,
    "POPCAT": 1.30,
    "RAY": 1.30,
    "SOL": 0.90,
    "WETH": 0.75,
    "WIF": 1.25,
}
BETA_POWER = 1.5
GROSS_FULL = 0.99
GROSS_MID = 0.72
GROSS_BEAR = 0.40
LOOKBACK = 12          # bars for the median-momentum gate
REBALANCE_EVERY = 12   # bars between rebalances
MID_BELOW = -0.008     # median 12h return under this -> mid exposure
BEAR_BELOW = -0.025    # median 12h return under this -> bear exposure
BAND = 0.015           # ignore drifts under 1.5% of equity
BUY_SLIPPAGE_BPS = 300
SELL_SLIPPAGE_BPS = 1000

closes = {}        # symbol -> [close, ...] in arrival order
orders_sent = 0
buy_next = False   # sells went out last bar; buys go out this bar
started = False


def median(values):
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def gross_exposure(local):
    if local < LOOKBACK:
        return GROSS_FULL
    rets = []
    for hist in closes.values():
        if len(hist) > LOOKBACK and hist[-1 - LOOKBACK] > 0:
            rets.append(hist[-1] / hist[-1 - LOOKBACK] - 1.0)
    if not rets:
        return GROSS_FULL
    med = median(rets)
    if med < BEAR_BELOW:
        return GROSS_BEAR
    if med < MID_BELOW:
        return GROSS_MID
    return GROSS_FULL


def targets(state, local):
    """Target notional (quote units) per symbol."""
    symbols = [s["symbol"] for s in state.hello["symbols"]]
    cap = state.hello["caps"]["max_weight_bps"] / 10000.0
    weights = {s: BETA.get(s, 1.0) ** BETA_POWER for s in symbols}
    total = sum(weights.values()) or 1.0
    gross = gross_exposure(local)
    return {
        s: int(state.equity * min(cap, gross * weights[s] / total))
        for s in symbols
    }


def held_value(state, symbol):
    held = state.positions.get(symbol)
    return state.value(symbol, held.qty) if held else 0


def buy_orders(state, target, cash):
    orders = []
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    # Largest shortfall first; symbol name breaks ties deterministically.
    ranked = sorted(target, key=lambda s: (-(target[s] - held_value(state, s)), s))
    for symbol in ranked:
        need = target[symbol] - held_value(state, symbol)
        if need <= state.equity * BAND:
            continue
        spend = min(need, cash, state.weight_room(symbol))
        if spend < min_notional:
            continue
        orders.append({
            "side": "buy",
            "symbol": symbol,
            "notional_quote_units": spend,
            "max_slippage_bps": BUY_SLIPPAGE_BPS,
        })
        cash -= spend
    return orders


def sell_orders(state, target):
    orders = []
    for symbol in sorted(target):
        held = state.positions.get(symbol)
        if not held:
            continue
        value = held_value(state, symbol)
        excess = value - target[symbol]
        if excess <= state.equity * BAND or value <= 0:
            continue
        qty = held.qty if excess >= value else held.qty * excess // value
        if qty <= 0:
            continue
        orders.append({
            "side": "sell",
            "symbol": symbol,
            "qty": qty,
            "max_slippage_bps": SELL_SLIPPAGE_BPS,
        })
    return orders


def on_batch(state, batch):
    global orders_sent, buy_next, started
    for bar in batch["bars"]:
        closes.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    local = state.seq - state.warmup_bars
    target = targets(state, local)
    orders = []

    if not started:
        started = True
        # First tradable bar: build the basket (band does not apply).
        cash = state.cash
        min_notional = int(state.hello["fees"]["min_notional_quote_units"])
        for symbol in sorted(target):
            spend = min(target[symbol], cash, state.weight_room(symbol))
            if spend >= min_notional:
                orders.append({
                    "side": "buy",
                    "symbol": symbol,
                    "notional_quote_units": spend,
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                })
                cash -= spend
    elif buy_next:
        buy_next = False
        orders = buy_orders(state, target, state.cash)
    elif local >= LOOKBACK and local % REBALANCE_EVERY == 0:
        orders = sell_orders(state, target)
        orders += buy_orders(state, target, state.cash)
        if any(o["side"] == "sell" for o in orders):
            buy_next = True
    elif local in (30, 54) and orders_sent < 10 and state.positions:
        # Flat-market insurance for the minimum-trade guardrail: trim the
        # largest holding a little; the buy side follows next bar.
        symbol = max(sorted(state.positions), key=lambda s: held_value(state, s))
        held = state.positions[symbol]
        qty = max(1, held.qty // 20)
        orders = [{
            "side": "sell",
            "symbol": symbol,
            "qty": qty,
            "max_slippage_bps": SELL_SLIPPAGE_BPS,
        }]
        buy_next = True

    cap = state.hello["caps"]["max_orders_per_bar"]
    orders = orders[:cap]
    orders_sent += len(orders)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
