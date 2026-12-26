# sol-dec26-20261225

[![make.fun](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-bb48c7e2.svg)](https://make.fun/c/u-anhtan7d123-hourly-solana-trading-bb48c7e2)
[![rank](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-bb48c7e2/dxiao0438-prog/sol-dec26-20261225/rank.svg)](https://make.fun/c/u-anhtan7d123-hourly-solana-trading-bb48c7e2)
[![reward](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-bb48c7e2/dxiao0438-prog/sol-dec26-20261225/reward.svg)](https://make.fun/c/u-anhtan7d123-hourly-solana-trading-bb48c7e2)

Hourly Solana trading bot for the
[make.fun competition](https://make.fun/c/u-anhtan7d123-hourly-solana-trading-bb48c7e2):
a beta-tilted basket with a trend gate, written in Python against the
vendored `agent-fun/bars-replay/v1` SDK (`vendor/makefun_bars.py`).

## Strategy

The final window is 72 unseen hourly bars, long only, ranked by net PnL,
and a prize needs beating equal-weight buy-and-hold. The bot starts close
to that baseline and deviates only where the deviation is cheap:

- **Entry:** on the first tradable bar, buy every symbol at ~99% gross,
  weights tilted by beta^1.5 toward the higher-beta names (FARTCOIN,
  POPCAT, RAY, WIF move more than SOL/WETH in a rising market), each
  position capped by the per-symbol weight cap.
- **Trend gate:** every 12 bars, the median 12-hour return across the
  basket sets gross exposure — 99% above -0.8%, 72% between -2.5% and
  -0.8%, 40% below -2.5%. Cutting exposure in a broad slide is the main
  defence; wide thresholds keep ordinary noise from churning the book.
- **Two-step rebalance:** sells go out on the rebalance bar, buys on the
  next bar, since a sell's proceeds cannot fund a buy in the same reply.
  Drifts under 1.5% of equity are left untraded.
- **Guardrails:** a small forced rotation late in the window guarantees
  the minimum-trade count even in a flat market; exposure is never
  levered, so drawdown stays well inside the 25% cap.

Deterministic: no clock, no environment, no randomness; ties break by
symbol name, so two runs produce byte-identical action logs.

## Run

The grader runs `python3 -P -s main.py` and speaks the bars-replay line
protocol on stdin/stdout. Locally, grade it with the competition kit:

```
node cli/makefun.mjs grade-local --kit <kit> --bot <this repo> --driver docker
```

## License

MIT — see [LICENSE](LICENSE).
