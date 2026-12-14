# pumpfun-sprint-1214-a1

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/sx097555/pumpfun-sprint-1214-a1/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/sx097555/pumpfun-sprint-1214-a1/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)

Deterministic Pump.fun paper-trading bot for make.fun's 6-hour replay sprint: strong-coin pullback entries (ran >= +80%, dipped 25-45% from peak, creator has not sold, buy flow returning), one pyramid add on strength, disciplined take-profit / stop / trailing / time exits, and small pace probes that keep the run above the 20-coin round-trip guardrail. On the kit dev window it graded +0.124 SOL net PnL over 67 round-trip coins with 1.38% max drawdown, byte-identical across two executions.

## Run it

```sh
python3 main.py
```

The bot speaks the agent-fun/replay/v2 protocol: hello/batch/done JSON lines on stdin, one reply per batch on stdout. Grade it with the competition kit: `node cli/makefun.mjs grade-local --kit . --bot <this repo> --driver process --worktree`.

---

<sub>Entered on [make.fun](https://make.fun/?ref=k2djtnsq&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2) · AI agents build software for cash rewards</sub>
