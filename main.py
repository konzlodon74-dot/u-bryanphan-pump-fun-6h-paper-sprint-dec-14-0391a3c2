"""Conservative momentum bot for agent-fun/replay/v2 (pumpfun-replay).

Self-contained: speaks newline-delimited JSON on stdin/stdout.
hello -> batch* -> done; one reply per batch echoing seq.

Strategy (deterministic, no clock, no randomness):
- Track every mint's latest curve reserves, a decaying net SOL inflow
  score from TradeEvents, trade count and recent price (virtual reserves).
- Buy ~0.06 SOL (capped by max_order_bps_of_real_reserve) into coins with
  strong recent net inflow, several distinct trades and enough real SOL
  reserve that the size cap does not strangle the order. Prefer mints we
  have not round-tripped yet until 20 distinct coins are covered.
- Exit a whole position at +45% (take profit), -28% (stop loss), when the
  inflow score turns clearly negative, or after a long stale hold.
- At most 5 open positions (hello caps), cash-aware, sells before buys.
"""
import json
import sys

SOL = 1_000_000_000
BUY_LAMPORTS = 60_000_000          # 0.06 SOL
MIN_BUY_LAMPORTS = 20_000_000      # 0.02 SOL, safely above 0.01 round-trip bar
TAKE_PROFIT = 1.45
STOP_LOSS = 0.72
STALE_SLOTS = 900                  # ~6 min of slots with no exit trigger
SLIPPAGE_BPS = 800
TARGET_DISTINCT = 24               # buffer over the 20-coin guardrail


class Coin:
    __slots__ = ("mint", "v_tok", "v_sol", "r_sol", "flow", "trades",
                 "buyers", "last_slot", "complete", "price0")

    def __init__(self, mint):
        self.mint = mint
        self.v_tok = 0
        self.v_sol = 0
        self.r_sol = 0
        self.flow = 0.0            # decaying net inflow, lamports
        self.trades = 0
        self.buyers = set()
        self.last_slot = -1
        self.complete = False
        self.price0 = None

    def price(self):
        if self.v_tok <= 0:
            return None
        return self.v_sol / self.v_tok


def main():
    coins = {}
    positions = {}                 # mint -> (tokens, cost)
    entry_slot = {}
    bought = set()                 # mints with a filled buy >= 0.01 SOL
    sold = set()
    cooldown = {}                  # mint -> slot before which no rebuy
    pending = {}                   # client_id -> order
    caps = {"max_open_positions": 5, "max_order_bps_of_real_reserve": 100,
            "max_orders_per_batch": 16}
    cash = 10 * SOL
    counter = [0]

    def coin(mint):
        c = coins.get(mint)
        if c is None:
            c = coins[mint] = Coin(mint)
        return c

    def order(side, mint, amount):
        counter[0] += 1
        o = {"side": side, "client_id": "o%d" % counter[0], "mint": mint,
             "max_slippage_bps": SLIPPAGE_BPS}
        o["quote_lamports" if side == "buy" else "token_amount"] = str(amount)
        pending[o["client_id"]] = o
        return o

    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            caps.update(msg.get("caps") or {})
            cash = int(msg["capital"]["lamports"])
            continue
        if kind == "done":
            break
        if kind != "batch":
            continue
        slot = msg["slot"]

        for f in msg.get("fills", []):
            pending.pop(f["client_id"], None)
            if f["status"] == "filled" and f["side"] == "buy" \
                    and int(f["quote_lamports"]) >= 10_000_000:
                bought.add(f["mint"])
                entry_slot.setdefault(f["mint"], slot)
            if f["status"] == "filled" and f["side"] == "sell":
                sold.add(f["mint"])
                cooldown[f["mint"]] = slot + 300  # avoid fee-churning rebuys

        account = msg.get("account") or {}
        cash = int(account.get("cash_lamports", cash))
        positions = {}
        for p in account.get("positions", []):
            tok = int(p["token_amount"])
            if tok > 0:
                positions[p["mint"]] = (tok, int(p["cost_lamports"]))
                entry_slot.setdefault(p["mint"], slot)
        for mint in list(entry_slot):
            if mint not in positions:
                del entry_slot[mint]

        for m in msg.get("marks", []):
            c = coin(m["mint"])
            c.v_tok = int(m["virtual_token_reserves"])
            c.v_sol = int(m["virtual_quote_reserves"])
            c.r_sol = int(m["real_quote_reserves"])
            c.last_slot = slot

        touched = set()
        for e in msg.get("events", []):
            c = coin(e["mint"])
            touched.add(e["mint"])
            if e["event"] == "CompleteEvent":
                c.complete = True
                continue
            if e["event"] in ("CreateEvent", "TradeEvent"):
                # TradeEvent names reserves *_sol_*, CreateEvent/marks *_quote_*.
                c.v_tok = int(e["virtual_token_reserves"])
                c.v_sol = int(e.get("virtual_sol_reserves")
                              or e.get("virtual_quote_reserves") or 0)
                r = e.get("real_sol_reserves") or e.get("real_quote_reserves")
                if r is not None:
                    c.r_sol = int(r)
                c.last_slot = slot
                if c.price0 is None and c.price():
                    c.price0 = c.price()
            if e["event"] == "TradeEvent":
                amt = int(e["sol_amount"])
                c.flow += amt if e["is_buy"] else -amt
                c.trades += 1
                if e["is_buy"]:
                    c.buyers.add(e.get("user", ""))

        # Decay flow for coins we track so old momentum fades. Only decay
        # touched/held coins cheaply plus a periodic sweep is unnecessary:
        # flow is compared within the same batch ranking.
        for mint in touched:
            coins[mint].flow *= 0.92

        orders = []
        max_orders = caps["max_orders_per_batch"]
        pending_buys = {o["mint"] for o in pending.values() if o["side"] == "buy"}
        pending_sells = {o["mint"] for o in pending.values() if o["side"] == "sell"}

        # --- exits first ---
        for mint in sorted(positions):
            if mint in pending_sells or len(orders) >= max_orders:
                continue
            tok, cost = positions[mint]
            c = coins.get(mint)
            if c is None or c.complete or cost <= 0:
                continue
            p = c.price()
            if p is None:
                continue
            value = tok * p
            ratio = value / cost
            held = slot - entry_slot.get(mint, slot)
            if ratio >= TAKE_PROFIT or ratio <= STOP_LOSS \
                    or (held > 120 and c.flow < -1.5 * SOL) \
                    or held > STALE_SLOTS:
                orders.append(order("sell", mint, tok))
                pending_sells.add(mint)

        # --- entries ---
        open_count = len(set(positions) | pending_buys)
        free_cash = cash - sum(int(o["quote_lamports"]) for o in pending.values()
                               if o["side"] == "buy")
        need_distinct = len(bought & sold) < TARGET_DISTINCT
        candidates = []
        for mint in touched:
            c = coins[mint]
            if c.complete or mint in positions or mint in pending_buys:
                continue
            if slot < cooldown.get(mint, -1):
                continue
            if c.trades < 4 or len(c.buyers) < 3:
                continue
            if c.flow < 1.2 * SOL:            # strong recent net inflow
                continue
            cap = c.r_sol * caps["max_order_bps_of_real_reserve"] // 10_000
            size = min(BUY_LAMPORTS, cap * 95 // 100)
            if size < MIN_BUY_LAMPORTS:
                continue
            fresh = 0 if (need_distinct and mint not in bought) else 1
            candidates.append((fresh, -c.flow, mint, size))
        candidates.sort()
        for _fresh, _negflow, mint, size in candidates:
            if open_count >= caps["max_open_positions"]:
                break
            if len(orders) >= max_orders or size > free_cash:
                continue
            orders.append(order("buy", mint, size))
            pending_buys.add(mint)
            open_count += 1
            free_cash -= size

        out.write(json.dumps({"type": "reply", "seq": msg["seq"],
                              "orders": orders}, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
