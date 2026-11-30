---
name: maya-strategy-research
description: Professional strategy-development discipline for the AgentMaya trading agent. Use this whenever the work touches what the agent trades or why — fixing or improving the strategy, adding or changing a setup, indicator, filter, sizing rule or exit, "making it profitable", tuning a parameter, backtesting or sweeping an idea, running or reading `python -m maya.research`, deciding whether to enable a setup for live/testnet trading, or interpreting backtest/research numbers — even if the user just says "the strategy loses money, fix it" or "add trading skills".
---

# Strategy research for AgentMaya

AgentMaya's plumbing (venues, risk limits, fees, tracing) is solid. What it
lacks is a strategy that makes money after costs: every pre-declared test so
far has failed (README, "Results"). This skill is how a professional quant would work
on that: every idea is a written, frozen hypothesis, measured once, net of
real costs, against a bar that rises with every attempt. Without that
discipline a trading system "finds" edges that are only the search itself,
and loses money live.

## The non-negotiables, and why

1. **Nothing reaches live trading without a research pass *and* a holdout
   pass.** A setup that has not passed stays off (`MAYA_*_ENABLED=false`).
   Turning on an unmeasured rule is the "random trading" the user wants to
   stop.

2. **Declare before you run.** A new idea is a new `register(Hypothesis(...))`
   in `maya/research/hypotheses.py`, with every parameter fixed in code and a
   comment that says the date, what motivated it, and what results were
   already seen. Never edit a hypothesis that has been run; register a new
   id. Editing after seeing results is tuning, however small the change.

3. **Every test counts.** The t-threshold is Bonferroni-corrected over all
   tests ever run, failures included (`maya/research/stats.py`). Do not rerun
   to fish for a better answer. If this machine's registry (`maya_journal.db`)
   doesn't hold the full history, pass `--prior-tests N`, where N is the
   number of tests run elsewhere; count the "needed" column in the README
   results table and add any runs since. An understated count lowers the bar
   illegitimately.

4. **Costs decide everything at short horizons.** Before proposing an idea,
   compare its plausible gross move per trade with the round trip: about
   10 bps on Binance taker, up to about 26 bps through the MetaMask Agent
   Wallet on Hyperliquid (exchange fee plus a 10 bps builder fee per side),
   plus funding on multi-day holds. The 1m and 15m order-flow ideas grossed
   about 0 bps, so the fee was the entire result. Favour horizons where the
   expected move is many times the cost. And judge an idea at the cost of
   the venue it will actually trade on: a pass at Binance taker costs does
   not carry over to Hyperliquid through MetaMask. Declare that cost
   (`costs.custom(...)`) in the hypothesis, or run a second declared check
   at it before going live.

5. **Don't relax the gates after the fact.** A pass needs: ≥100 trades,
   mean net > 0, t ≥ the corrected threshold, positive in ≥6 of 8
   sub-periods, and beating buy-and-hold after drift. A near-miss is a
   reason to declare a *new* hypothesis with a stated rationale, not to
   lower a gate.

6. **The holdout is one-shot and belongs to the user.** Only run
   `python -m maya.research holdout <id>` after a research pass, and only
   when the user agrees: the registry refuses a second run, and the 120 days
   are the only untouched data there is.

## Traps that make backtests lie

- **Look-ahead.** A signal may use only data known at the entry bar's
  close. Higher-timeframe bars publish only when the next bucket starts,
  swings need confirmed neighbours, and rolling windows end at the entry
  bar.
- **Survivorship.** Today's top coins are 2026's survivors. Test on the
  point-in-time universe (`PIT_UNIVERSE`, dead coins included). The trend
  result shrank once it ran on this list.
- **Fake order flow.** CVD must come from real taker-buy volume (Binance
  kline field 9). If the loader says it is reconstructing CVD, stop:
  conclusions about order flow from synthetic delta are worthless.
  Hyperliquid candles carry no taker volume.
- **Sizing hiding costs.** A sizing rule must set `Sample.weight`, which
  the harness applies to the *net* return and to the buy-and-hold hurdle.
  Never multiply only the gross return.
- **Correlated trades.** Coins move together, so per-trade t-stats read
  high. The sub-period rule and the holdout are the real check; mention
  this when a t-stat looks impressive.
- **Regime luck.** A pass that comes from one period (the 2021 bull run)
  is beta, not skill. Look at the sub-period row before believing a mean.

## Where ideas should come from

Prefer families with published, out-of-sample evidence, and say which paper
or practice an idea comes from in its declaration comment:

- **Time-series momentum / trend**, sized to a volatility target (Moskowitz,
  Ooi & Pedersen 2012). This is the only family here with a near-pass
  (`trend_30d_hold_7d_pit`). `trend_voltarget_pit` is its vol-targeted
  form.
- **Cross-sectional momentum**: long the strongest coins, short the
  weakest, market-neutral (Liu, Tsyvinski & Wu 2022). Neutrality removes
  the "the market just went up" explanation that failed gate 5 before.
- **Carry and funding.** Fading funding extremes failed here, and the
  crowded side kept winning. Any new funding idea must say why it differs.

Things already measured as failures (see `python -m maya.research failures`)
shouldn't be re-proposed under a new name. The `run` command prints them
first for exactly this reason.

### Ideas from outside are claims, not evidence

A strategy from a GitHub repo, a video, a thread or an equity-curve
screenshot carries no validation into this repo. Its published win rate and
backtest are the source's in-sample result. Before it becomes a hypothesis,
freeze all of it in the declaration comment, and record the source (URL,
commit, retrieval date):

- the instrument and venue (a stock or spot claim says nothing about a
  Hyperliquid perp), the timeframe, and how a bar closes;
- the exact formula, including how indicators are seeded;
- entry, abstention, stop, target and time exit;
- the costs and funding it assumed;
- how many variants the source tried before showing this one (parameter
  sets, coins, timeframes).

Those trials count towards the multiple-testing bar too, so add them to
`--prior-tests` when they are known, and say so when they aren't. If the
source can't supply a complete rule, it stays an idea: don't fill the gaps
with plausible defaults and call the result theirs. (Adapted from
galleonlabs/hypergrok-trading-desk, `desk-strategy-lab`, MIT.)

## Workflow

1. Read the README "Results" table and `python -m maya.research failures`.
2. Write down the idea, its source, and the cost math (point 4) in the chat
   before coding. If the plausible gross edge doesn't clearly exceed the
   round trip, say so and stop.
3. Declare the hypothesis (point 2) and add tests. The tests should check
   no look-ahead, that costs scale with any weight, and that the
   declaration matches its stated coins, window and costs. Run
   `python -m pytest -q` and `ruff check maya tests --select F,E9,B`.
4. Get the data. `python -m maya.research run` fetches Binance klines. If
   the API is geo-blocked (HTTP 451), download the monthly zips from
   `data.binance.vision`, check them against their `.CHECKSUM` files, and
   load them with `python -m maya.data.download --import-dumps ...`.
5. Run `python -m maya.research run <id> --prior-tests N` once. Report the
   summary block verbatim: trades, mean gross and net bps, t against the
   threshold, the sub-period row, the buy-and-hold excess, and the reasons.
6. Record the outcome in the README results table, pass or fail.
7. On a pass, ask the user before spending the holdout. On a holdout pass,
   wire the strategy into the live agent behind a setting that defaults to
   off. Then dry-run, then minimum size (`MAYA_PERPS_DRY_RUN`,
   `MAYA_PERPS_MIN_SIZE`), and only then normal size. Keep every
   `RiskLimits` value untouched.

## Once a strategy trades: review from the venue record

Research assumed a fee, a slippage and a funding rate. Live trading charges
the real ones. Review each closed trade from the exchange record (fills,
order history, funding payments), not from the agent's logs. Grade it on
two separate scores:

- **Process**: did every stage happen in order? That means the risk gate
  passed, there was one send, the stop rested at the venue for the whole
  life of the position (any gap in minutes is a break), and the position
  reconciled with the journal.
- **Outcome**: the result in R and USD after fees and funding, with no
  adjectives.

Weekly, compare realised fees, slippage and funding with what the hypothesis
assumed. If live costs run above the research costs, the research pass no
longer applies at those costs: re-check it with a `custom` cost model as a
new declared hypothesis before trading on. A good outcome with a broken
process is luck; a bad outcome with a clean process is variance. (Adapted
from galleonlabs/hypergrok-trading-desk, `desk-post-trade-review`, MIT.)

## How to talk about results

Say plainly whether it passed and why. Never call the strategy profitable on
a research pass alone, and never present a gross number as the result. When
something fails, the honest summary is the most useful output: "−9.6 bps per
trade after costs, t −1.39 vs 2.00 needed, positive in 2 of 8 periods" tells
the user more than any reassurance.
