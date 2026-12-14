"""Deterministic Pump.fun paper-trading bot for make.fun pumpfun-replay/v2.

Protocol: hello / batch / done JSON lines on stdin, one reply per batch on
stdout (echoing seq), orders decided on a slot fill two slots later.

Strategy (chosen after comparing three candidates on the kit dev data):
strong-coin pullback entry with one pyramid add, plus small pace probes so
the run always clears the 20-coin round-trip guardrail inside a 6h window.

- Entry: a coin that already ran >= +80% from creation, pulled back
  25-45% from its peak, still has >= 5 SOL real reserves and >= 20 distinct
  buyers, whose creator has not sold, and whose last-30-slot buy flow
  beats sell flow with >= 0.2 SOL of buys. Stake 0.10 SOL, always capped
  at 95% of the harness size cap (1% of real reserves); bigger stakes
  lost to price impact in dev replay.
- Pyramid: one add of 1.5x stake (capped the same way) once the position
  is +15% over blended cost.
- Exits: +35% take profit, -10% stop, trailing stop (arm +12%, trail 8%),
  300-slot max hold, stale-tape exit, creator-sell exit, curve complete.
- Pace probes: if round-trip coins lag the pace needed for 24 coins in
  ~54,000 slots, take 0.02 SOL probes on fresh coins with early demand
  (age <= 15 slots, +5..150%, >= 2 stranger buyers), exited at +15%/-10%
  or after 30 slots. At most two probes open at once.
- One entry per coin (pyramid add aside); at most 5 open positions.

The sniper and momentum candidate branches stay in the file behind the
STRATEGY switch so the comparison that picked pullback is reproducible.
No clock, no environment, no randomness: same input, same orders.
"""

import json
import sys
from collections import deque

SOL = 1_000_000_000
STRATEGY = "pullback"  # "sniper" | "pullback" | "momentum"

STAKE = 100_000_000          # 0.10 SOL, capped by 1% of real reserves
MIN_STAKE = 10_000_000       # 0.01 SOL: guardrail round-trip minimum
PROBE_STAKE = 20_000_000     # 0.02 SOL pace probes
SLIPPAGE_BPS = 5000

TP = 0.35
SL = 0.10
TRAIL_ARM = 0.12
TRAIL = 0.08
MAX_HOLD = 300
STALE_AGE = 40
STALE_GAP = 30
ADD_TRIGGER = 0.15
ADD_MULT = 1.5
MAX_ADDS = 1


class Coin:
    __slots__ = ("created", "creator", "price0", "price", "peak", "real",
                 "buyers", "first_buyers", "creator_buy", "creator_sold",
                 "last_trade_slot", "recent", "complete")

    def __init__(self, slot):
        self.created = slot
        self.creator = None
        self.price0 = None
        self.price = None
        self.peak = 0.0
        self.real = 0
        self.buyers = set()
        self.first_buyers = set()
        self.creator_buy = 0
        self.creator_sold = False
        self.last_trade_slot = slot
        self.recent = deque()
        self.complete = False


class Bot:
    def __init__(self, hello):
        self.caps = hello["caps"]
        self.tx_fee = (int(hello["fees"]["base_fee_lamports"])
                       + int(hello["fees"]["priority_fee_lamports"]))
        self.coins = {}
        self.positions = {}       # mint -> [tokens, cost]
        self.entry_slot = {}      # mint -> slot first held
        self.peak_price = {}      # mint -> peak price while held
        self.adds = {}            # mint -> pyramid adds sent
        self.pending = {}         # client_id -> order dict
        self.traded = set()       # mints with a filled buy
        self.buy_lamports = {}    # mint -> filled buy lamports
        self.probes = set()
        self.cash = int(hello["capital"]["lamports"])
        self.first_slot = None
        self.next_id = 1

    # -- state folding -----------------------------------------------------
    def coin(self, mint, slot):
        c = self.coins.get(mint)
        if c is None:
            c = Coin(slot)
            self.coins[mint] = c
        return c

    def apply(self, batch):
        slot = batch["slot"]
        if self.first_slot is None:
            self.first_slot = slot
        for f in batch["fills"]:
            self.pending.pop(f["client_id"], None)
            if f["side"] == "buy" and f["status"] == "filled":
                self.traded.add(f["mint"])
                self.buy_lamports[f["mint"]] = (
                    self.buy_lamports.get(f["mint"], 0)
                    + int(f["quote_lamports"]))
        self.cash = int(batch["account"]["cash_lamports"])
        self.positions = {}
        for p in batch["account"]["positions"]:
            tokens = int(p["token_amount"])
            if tokens > 0:
                self.positions[p["mint"]] = [tokens, int(p["cost_lamports"])]
                if p["mint"] not in self.entry_slot:
                    self.entry_slot[p["mint"]] = slot
        for mint in list(self.entry_slot):
            if mint not in self.positions:
                del self.entry_slot[mint]
                self.peak_price.pop(mint, None)
        for m in batch["marks"]:
            c = self.coin(m["mint"], m["slot"])
            vt = int(m["virtual_token_reserves"])
            vq = int(m["virtual_quote_reserves"])
            if vt > 0:
                c.price = vq / vt
                if c.price0 is None:
                    c.price0 = c.price
                    c.created = m["slot"]
                c.peak = max(c.peak, c.price)
            c.real = int(m["real_quote_reserves"])
        touched = []
        for e in batch["events"]:
            mint = e["mint"]
            c = self.coin(mint, slot)
            kind = e["event"]
            if kind == "CreateEvent":
                c.created = slot
                c.creator = e.get("creator") or e.get("user")
                vt = int(e["virtual_token_reserves"])
                vq = int(e["virtual_quote_reserves"])
                c.price = vq / vt if vt else None
                c.price0 = c.price
                c.peak = c.price or 0.0
                c.real = int(e.get("real_quote_reserves") or 0)
                c.last_trade_slot = slot
            elif kind == "TradeEvent":
                vt = int(e["virtual_token_reserves"])
                vq = int(e["virtual_quote_reserves"])
                c.price = vq / vt if vt else c.price
                if c.price0 is None:
                    c.price0 = c.price
                    c.created = slot
                if c.price:
                    c.peak = max(c.peak, c.price)
                c.real = int(e["real_quote_reserves"])
                c.last_trade_slot = slot
                amount = int(e.get("quote_amount") or e.get("sol_amount") or 0)
                if e["is_buy"]:
                    c.buyers.add(e["user"])
                    if slot - c.created <= 10:
                        c.first_buyers.add(e["user"])
                    if e["user"] == c.creator:
                        c.creator_buy += amount
                elif e["user"] == c.creator:
                    c.creator_sold = True
                c.recent.append((slot, bool(e["is_buy"]), amount, e["user"]))
                while c.recent and c.recent[0][0] < slot - 120:
                    c.recent.popleft()
                touched.append(mint)
            else:  # CompleteEvent
                c.complete = True
                touched.append(mint)
        return touched

    # -- helpers -----------------------------------------------------------
    def pending_mints(self, side):
        return {o["mint"] for o in self.pending.values() if o["side"] == side}

    def free_cash(self):
        free = self.cash
        for o in self.pending.values():
            free -= self.tx_fee
            if o["side"] == "buy":
                free -= o["quote_lamports"]
        return free

    def order(self, orders, side, mint, amount):
        cid = "o%d" % self.next_id
        self.next_id += 1
        key = "quote_lamports" if side == "buy" else "token_amount"
        o = {"side": side, "client_id": cid, "mint": mint,
             key: str(amount), "max_slippage_bps": SLIPPAGE_BPS}
        orders.append(o)
        self.pending[cid] = {"side": side, "mint": mint,
                             "quote_lamports": amount if side == "buy" else 0}

    def buy_amount(self, c, stake):
        cap = int(c.real // 100 * 0.95)
        return int(min(stake, cap))

    # -- decisions ---------------------------------------------------------
    def decide(self, slot, touched):
        orders = []
        max_orders = self.caps["max_orders_per_batch"]
        max_pos = self.caps["max_open_positions"]
        pending_sell = self.pending_mints("sell")
        pending_buy = self.pending_mints("buy")

        # exits first, worst positions are just handled in holding order
        for mint, (tokens, cost) in list(self.positions.items()):
            if len(orders) >= max_orders or mint in pending_sell:
                continue
            c = self.coins.get(mint)
            if c is None or not c.price or tokens <= 0:
                continue
            self.peak_price[mint] = max(self.peak_price.get(mint, c.price),
                                        c.price)
            avg = cost / tokens
            ret = c.price / avg - 1.0
            age = slot - self.entry_slot.get(mint, slot)
            if mint in self.probes:
                sell = (ret >= 0.15 or ret <= -0.10 or age >= 30
                        or c.complete)
            else:
                trail_gain = self.peak_price[mint] / avg - 1.0
                sell = (
                    c.complete
                    or ret <= -SL
                    or ret >= TP
                    or (trail_gain >= TRAIL_ARM
                        and c.price <= self.peak_price[mint] * (1.0 - TRAIL))
                    or age >= MAX_HOLD
                    or (c.creator_sold and age > 5)
                    or (age >= STALE_AGE
                        and slot - c.last_trade_slot >= STALE_GAP)
                )
            if sell:
                self.order(orders, "sell", mint, tokens)
                pending_sell.add(mint)

        # one pyramid add on a winning pullback position
        if STRATEGY == "pullback":
            for mint, (tokens, cost) in list(self.positions.items()):
                if len(orders) >= max_orders:
                    break
                if mint in pending_buy or mint in pending_sell:
                    continue
                if mint in self.probes or self.adds.get(mint, 0) >= MAX_ADDS:
                    continue
                c = self.coins.get(mint)
                if c is None or not c.price or tokens <= 0 or c.complete:
                    continue
                if c.price / (cost / tokens) - 1.0 < ADD_TRIGGER:
                    continue
                if c.real < 3 * SOL:
                    continue
                amount = self.buy_amount(c, int(STAKE * ADD_MULT))
                if amount >= MIN_STAKE and self.free_cash() >= amount + self.tx_fee:
                    self.order(orders, "buy", mint, amount)
                    pending_buy.add(mint)
                    self.adds[mint] = self.adds.get(mint, 0) + 1

        # fresh entries, in tape order, one entry per coin ever
        seen = set()
        for mint in touched:
            if len(orders) >= max_orders:
                break
            if mint in seen or mint in self.positions or mint in pending_buy:
                continue
            seen.add(mint)
            if len(self.positions) + len(pending_buy) >= max_pos:
                break
            if mint in self.traded:
                continue
            c = self.coins[mint]
            if c.complete or not c.price or not c.price0:
                continue
            if not self.entry_signal(c, slot):
                continue
            amount = self.buy_amount(c, STAKE)
            if amount < MIN_STAKE:
                continue
            if self.free_cash() < amount + self.tx_fee:
                continue
            self.order(orders, "buy", mint, amount)
            pending_buy.add(mint)

        # pace probes: keep round-trip pace for the 20-coin guardrail
        elapsed = slot - (self.first_slot or slot)
        required = min(24, int(24 * elapsed / 54000)
                       + (2 if elapsed > 6000 else 0))
        have = (sum(1 for a in self.buy_lamports.values() if a >= MIN_STAKE)
                + len(pending_buy))
        probes_open = (sum(1 for m in self.positions if m in self.probes)
                       + sum(1 for m in pending_buy if m in self.probes))
        if have < required and probes_open < 2:
            seen = set()
            for mint in touched:
                if len(orders) >= max_orders or have >= required:
                    break
                if (mint in seen or mint in self.positions
                        or mint in pending_buy or mint in self.traded):
                    continue
                seen.add(mint)
                if len(self.positions) + len(pending_buy) >= max_pos:
                    break
                c = self.coins[mint]
                if c.complete or not c.price or not c.price0:
                    continue
                age = slot - c.created
                gain = c.price / c.price0 - 1.0
                if age > 15 or not (0.05 <= gain <= 1.5):
                    continue
                if len(c.first_buyers - {c.creator}) < 2:
                    continue
                amount = self.buy_amount(c, PROBE_STAKE)
                if amount < 12_000_000:
                    continue
                if self.free_cash() < amount + self.tx_fee:
                    continue
                self.order(orders, "buy", mint, amount)
                pending_buy.add(mint)
                self.probes.add(mint)
                have += 1
        return orders

    def entry_signal(self, c, slot):
        age = slot - c.created
        gain = c.price / c.price0 - 1.0
        from_peak = c.price / c.peak - 1.0 if c.peak else 0.0
        peak_gain = c.peak / c.price0 - 1.0
        recent_buy = sum(a for s, b, a, u in c.recent
                         if b and s >= slot - 30)
        recent_sell = sum(a for s, b, a, u in c.recent
                          if not b and s >= slot - 30)
        if STRATEGY == "sniper":
            return (age <= 10 and 0.20 <= gain <= 1.0
                    and len(c.first_buyers - {c.creator}) >= 3
                    and SOL // 20 <= c.creator_buy <= 5 * SOL // 2
                    and not c.creator_sold)
        if STRATEGY == "momentum":
            recent_buyers = len({u for s, b, a, u in c.recent
                                 if b and s >= slot - 60})
            return (10 <= age <= 300 and 0.2 <= gain <= 0.8
                    and from_peak >= -0.10 and c.real >= 5 * SOL
                    and recent_buyers >= 8
                    and recent_buy > recent_sell * 1.5
                    and recent_buy >= SOL // 2 and not c.creator_sold)
        # pullback: strong coin, real dip, buyers stepping back in
        return (10 <= age <= 400 and peak_gain >= 0.8
                and -0.45 <= from_peak <= -0.25
                and c.real >= 5 * SOL and len(c.buyers) >= 20
                and not c.creator_sold
                and recent_buy > recent_sell
                and recent_buy >= SOL // 5)


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            touched = bot.apply(msg)
            orders = bot.decide(msg["slot"], touched)
            out.write(json.dumps(
                {"type": "reply", "seq": msg["seq"], "orders": orders},
                separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
