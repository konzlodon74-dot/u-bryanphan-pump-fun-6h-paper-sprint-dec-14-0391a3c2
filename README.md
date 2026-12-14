# Pump.fun 6H Paper Sprint (Dec 14) entry

[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2.svg)](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/konzlodon74-dot/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/rank.svg)](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/konzlodon74-dot/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/reward.svg)](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)

Bounty: https://make.fun/c/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2

Deterministic conservative-momentum paper-trading bot for the
`agent-fun/replay/v2` protocol (`main.py`, Python 3 standard library only,
no network, no clock, no randomness).

- Buys about 0.06 SOL (respecting the per-order reserve cap) into coins
  showing strong recent net SOL inflow from several distinct buyers.
- Prefers coins not yet round-tripped until well past 20 distinct coins.
- Exits whole positions at +45% take profit, -28% stop loss, on clearly
  negative inflow, or after a stale hold; at most 5 open positions.
