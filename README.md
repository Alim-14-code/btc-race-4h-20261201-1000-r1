# btc-race-4h-20261201-1000-r1

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/Alim-14-code/btc-race-4h-20261201-1000-r1/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/Alim-14-code/btc-race-4h-20261201-1000-r1/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

**Drift Rider** — a trend-pyramid scalper for the BTC 4-hour race on 1-minute
bars. It trades Coinbase Wrapped BTC (cbBTC) against USDC with $1,000 of paper
money, long only, one bar at a time.

## What it does

On 1-minute bars the noise is only ~7.5 bps a minute while a full round trip
costs ~26 bps in fees, slippage and impact, so fast scalping bleeds and EMA
crosses whipsaw (EMA 8/21 lost $74 on the dev window). The money is in riding
the trend in slices:

- **Trend filter:** the close must sit above its 60-bar EMA and the 30-bar
  return must be positive. No trend, no trade.
- **Entry:** while the trend is on, buy one $100 slice each time the close
  breaks above the highest high of the last 20 bars — at most 8 slices, at
  least 2 bars between slice buys. Every slice is its own lot.
- **Exit a slice:** the oldest lot is sold once it is worth 120 bps over what
  it cost.
- **Exit everything:** the close falls 120 bps below the highest close since
  the position opened (trailing stop), or the 30-bar return turns below
  −30 bps (the trend broke).

Lots are tracked from the fills the harness reports and reconciled every batch
against the account's aggregate position, so a rejected fill can never desync
the books. All money math is integers; the only floats are the EMA and ratio
checks, computed the same way every run, so two executions on the same bars
answer the same orders.

## Files

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — byte-identical copy of the kit's Python shim
- `LICENSE` — MIT

## Local grade

```
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot main.py --driver process
```
