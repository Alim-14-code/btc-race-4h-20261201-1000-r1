"""Drift Rider: a trend-pyramid scalper for the BTC 4h race on 1-minute bars.

The idea, learned the hard way on the dev window: on 1-minute bars the noise is
only ~7.5 bps a minute while a full round trip costs ~26 bps, so fast scalping
bleeds and EMA crosses whipsaw (the EMA 8/21 baseline lost $74 on the dev
window). The money is in riding the trend in slices:

- Trend filter: the close must sit above its 60-bar EMA and the 30-bar return
  must be positive. No trend, no trade; cash earns nothing but loses nothing.
- Entry: when the trend is on, buy one $100 slice each time the close breaks
  above the highest high of the last 20 bars, at most 8 slices, at least 2 bars
  between slice buys. Every slice is its own lot with its own cost basis.
- Exit a slice: the oldest lot is sold once it is worth 120 bps over what it
  cost (take-profit per lot, oldest first).
- Exit everything: the close falls 120 bps below the highest close since the
  position opened (trailing stop), or the 30-bar return turns below -30 bps
  (the trend broke).

Lots are tracked from the fills the harness reports, reconciled every batch
against the account's aggregate position, so a rejected or partial fill can
never desync the books. All money math is integers (USDC raw units and
satoshis); the only floats are the EMA and ratio checks, computed the same way
every run, so two executions on the same bars answer the same orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
SLICE_USDC_RAW = 100_000_000  # $100 per slice (the minimum notional)
MAX_LOTS = 8
MIN_GAP_BARS = 2
N_HI = 20          # Donchian breakout window (bars)
MOM_W = 30         # momentum window (bars)
EMA_LONG = 60      # long trend filter (bars)
TP_BPS = 120       # take-profit per lot, in bps over its cost
TRAIL_BPS = 120    # trailing stop, in bps below the peak close
EXIT_MOM_BPS = -30  # give up the trend when the 30-bar return is this far under
MAX_SLIPPAGE_BPS = 100
SEED_BARS = 60     # bars of history before the first trade


class Rider:
    def __init__(self):
        self.closes = []       # raw price units (1e-5 USD), oldest first
        self.highs = []        # raw high per bar
        self.ema = None        # EMA(60) of closes, float
        self.ema_warm = []     # first EMA_LONG closes, for seeding
        self.lots = []         # [qty_sat (int), cost_raw (int)], oldest first
        self.pending = {}      # client_id -> ("buy", notional) | ("sell", qty)
        self.last_buy_seq = -10 ** 9
        self.peak = 0          # highest close while a position is open
        self.n_buys = 0
        self.n_sells = 0
        self.n_sent = 0        # every order sent, so client ids never repeat

    def _apply_fills(self, batch):
        for f in batch.get("fills", []):
            if f.get("symbol") != SYMBOL:
                continue
            cid = f.get("client_id")
            order = self.pending.pop(cid, None)
            if f.get("status") != "filled" or order is None:
                continue
            qty = int(f["qty"])
            if order[0] == "buy":
                # cost is the cash the buy spent: the order's notional.
                self.lots.append([qty, int(order[1])])
                self.n_buys += 1
            else:
                # sells consume the oldest lots first, pro-rata on cost.
                rem = qty
                while rem > 0 and self.lots:
                    take = min(self.lots[0][0], rem)
                    old = self.lots[0][0]
                    self.lots[0][0] -= take
                    if old > 0:
                        self.lots[0][1] = self.lots[0][1] * (old - take) // old
                    rem -= take
                    if self.lots[0][0] <= 0:
                        self.lots.pop(0)
                self.n_sells += 1

    def _reconcile(self, state):
        """If my lots ever disagree with the account, trust the account."""
        held = state.positions.get(SYMBOL)
        have = sum(l[0] for l in self.lots)
        if held is None:
            if have != 0:
                self.lots = []
            return
        if have != held.qty:
            if held.qty == 0:
                self.lots = []
            else:
                self.lots = [[held.qty, held.cost]]

    def on_batch(self, state, batch):
        self._apply_fills(batch)
        self._reconcile(state)
        for bar in batch.get("bars", []):
            if bar.get("symbol") != SYMBOL:
                continue
            c = int(bar["c"])
            h = int(bar["h"])
            self.closes.append(c)
            self.highs.append(h)
            if self.ema is None:
                self.ema_warm.append(c)
                if len(self.ema_warm) == EMA_LONG:
                    self.ema = sum(self.ema_warm) / EMA_LONG
            else:
                self.ema += (2.0 / (EMA_LONG + 1)) * (c - self.ema)
        if state.warming_up:
            return []
        if len(self.closes) < SEED_BARS or self.ema is None:
            return []
        close = self.closes[-1]
        total_qty = sum(l[0] for l in self.lots)
        if total_qty > 0 and close > self.peak:
            self.peak = close
        mom_bps = (close * 10000) // self.closes[-1 - MOM_W] - 10000 \
            if len(self.closes) > MOM_W else 0
        trend_ok = close > self.ema and mom_bps > 0
        # --- exits first ---
        if total_qty > 0:
            if self.peak and close * 10000 <= self.peak * (10000 - TRAIL_BPS):
                return [self._sell(state, total_qty)]
            if mom_bps < EXIT_MOM_BPS:
                return [self._sell(state, total_qty)]
            oldest = self.lots[0]
            # value of the oldest lot at this close, in USDC raw units.
            value = oldest[0] * close // 10 ** 7
            if value * 10000 >= oldest[1] * (10000 + TP_BPS):
                return [self._sell(state, oldest[0])]
        # --- entries ---
        if trend_ok and len(self.lots) < MAX_LOTS \
                and state.seq - self.last_buy_seq >= MIN_GAP_BARS:
            prev_highs = self.highs[-1 - N_HI:-1]
            if len(prev_highs) == N_HI and close > max(prev_highs):
                if state.cash >= SLICE_USDC_RAW:
                    if total_qty == 0:
                        self.peak = close
                    self.last_buy_seq = state.seq
                    return [self._buy(state)]
        return []

    def _buy(self, state):
        self.n_sent += 1
        cid = "o%d" % self.n_sent
        order = {"side": "buy", "symbol": SYMBOL,
                 "notional_quote_units": SLICE_USDC_RAW,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid}
        self.pending[cid] = ("buy", SLICE_USDC_RAW)
        return order

    def _sell(self, state, qty):
        self.n_sent += 1
        cid = "o%d" % self.n_sent
        order = {"side": "sell", "symbol": SYMBOL, "qty": int(qty),
                 "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid}
        self.pending[cid] = ("sell", int(qty))
        return order


_RIDER = Rider()


def on_batch(state, batch):
    return _RIDER.on_batch(state, batch)


makefun_bars.run(on_batch)
