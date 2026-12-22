# AgentMaya

Autonomous AI trading agent for Binance USD-M Perpetual Futures — 1-minute order-flow scalping using a Fabervaale-style methodology (CVD, Volume Profile, absorption patterns) with strict, hard-coded risk management.

## Documentation

- [**Architecture & Technical Specification**](docs/MAYA_TRADING_SYSTEM_SPEC.md) — the full design blueprint covering all seven system layers (data ingestion, signal processing, strategy engine, risk management, execution, learning/analytics, and monitoring), technology stack, development phases, cost estimates, security requirements, and go/no-go gates.
- [**Running the agent**](docs/RUNNING.md) — install, run modes, the demo scenario, and the LangGraph wiring.

## Quick start

```bash
python -m pip install -r requirements.txt

# Run the full agent in simulation mode (no API keys, no real orders):
python -m maya

# Watch a trade flow through every layer via a scripted setup:
MAYA_SCENARIO=true MAYA_MAX_CANDLES=0 python -m maya

# Tests:
python -m pytest -q

# Declared research hypotheses and what has been tested:
python -m maya.research list
python -m maya.research registry
```

## Implementation

A runnable **LangGraph** application implementing the 7-layer architecture. The
graph is invoked once per candle:

```
START → manage (L5) → signal (L2) → strategy (L3) → learning (L6) → risk (L4) → execution (L5) → END
```

```
maya/
  agents/      # the desk — Atlas, Echo, Flow, Sentinel + Maya's conference
  data/        # L1 ingestion — simulated, scenario & ccxt feeds + models
  signals/     # L2 order flow, volume profile, absorption, AMT phase,
               #    higher-timeframe folding, technicals, patterns
  strategy/    # L3 three setups, confluence scoring, optional LLM veto
  risk/        # L4 hard limits, kill switch, position sizing
  execution/   # L5 paper, ccxt & MetaMask brokers, position management
  fees.py      # per-venue fee model: maker/taker + MetaMask builder fee
  scanner.py   # multi-coin scanner; scan_run.py trades its best pick
  journal/     # L6 SQLite trade journal + performance metrics + lessons table
  learning/    # L6 lessons from losing trades and the veto that reads them
  research/    # hypothesis harness: holdout, registry, corrected t, costs
  timeframe.py # single source of truth for timeframe parsing
  graph.py     # LangGraph StateGraph wiring the layers
  run.py       # ingestion loop / CLI entrypoint
tests/         # indicators, risk limits, agents, end-to-end pipeline
```

## The desk

Six pipeline agents run in order each candle; four analysts sit inside Maya
and file an opinion on the same bar. Node keys are unchanged — these are names
for humans reading logs.

| Agent | Node | Duty |
|---|---|---|
| **Warden** | `manage` | Watches open positions; journals every close |
| **Iris** | `signal` | Perception — order flow, profile, ATR, HTF, patterns |
| **Maya** | `strategy` | Runs the conference and decides |
| **Mentor** | `learning` | Reads past trades in the same context; can only veto |
| **Sentinel** | `risk` | Hard limits and kill switch; absolute veto |
| **Hermes** | `execution` | Places orders; decides nothing |

Analysts: **Atlas** (support/resistance zones, structure), **Echo**
(candlestick patterns weighted by *where* they print), **Flow** (CVD,
absorption, delta), and **Sentinel** again — so risk states its case rather
than vetoing silently.

Maya declines when the desk is split: two analysts pointing opposite ways is a
reason to stand down, not to size small.

> **The desk is an analysis layer, not a signal source.** It was measured to the
> same standard as everything else and did not predict: `maya_verdict` held its
> claimed direction in only 3/8, 4/8 and 2/8 sub-periods on BTC/ETH/SOL, and no
> condition was correct-signed with `|t| > 2` and unanimous. So `desk.confer()`
> is deliberately **not** wired into the trading decision — it exists to make
> the system's reasoning readable, which it does well.

## Fees decide what is tradable

Through the MetaMask Agent Wallet a Hyperliquid round trip costs up to
**0.26%** of the position: exchange fees plus MetaMask's builder fee, on both
legs. Fees scale with size just as profit does, so only a larger move per
trade beats them. A 1m scalp aiming for 0.5% gives half its target to fees
and needs a 70% win rate to break even. A 1h swing aiming for 6% gives up 4%.
Every trade is now screened **net of fees** (net R:R ≥ 2.5, fees ≤ 20% of the
target), and the real fee figures are read from `mm perps quote` at startup.
See [the fee section](docs/RUNNING.md#fees-what-a-trade-really-costs-and-the-fee-gate).

## Multi-coin scanner

`python -m maya.scanner` reads every liquid Hyperliquid perp and runs each
through the same strategy, the chart desk and the fee gate. It ranks what's
left by net R:R after fees. `python -m maya.scan_run` trades the best
candidate (one position at a time, every hard limit intact).
`python -m maya.backtest.sweep` measures which coins and timeframes pay
after fees **before** any money is committed.

## Order flow is real

CVD comes from Binance kline field 9 (`taker_buy_base_volume`) — the exchange's
own aggressive-buy total — so `delta = 2*taker_buy - volume` exactly. This
module previously synthesised ticks from candle direction, which made every
CVD-derived signal a function of the generator rather than the market.

## Venues

Execution targets one venue per run (`MAYA_VENUE`);
the signal, strategy and risk layers are venue-agnostic and unchanged by the
choice.

| `MAYA_VENUE` | Venue | Auth | Status |
|---|---|---|---|
| `binance` (default) | Binance USD-M perps via ccxt | API key/secret | The tested path |
| `hyperliquid` | Hyperliquid perps via the MetaMask Agent Wallet `mm` CLI (v7.1) | Self-custodial wallet, no exchange keys | Unit-tested against the v7.1 CLI, **no venue hours yet** |
| `hyperliquid` with `MAYA_HL_BROKER=sdk` | Hyperliquid perps via the official Python SDK, testnet by default | API wallet key (cannot withdraw) | Unit-tested against a fake venue, **never run against the venue** |

A MetaMask wallet cannot trade Binance and a Binance key cannot trade
Hyperliquid — selecting `hyperliquid` moves execution to a different market,
it does not connect MetaMask to Binance. Read the caveats in
[`docs/RUNNING.md`](docs/RUNNING.md#trading-hyperliquid-via-the-metamask-agent-wallet-maya_venuehyperliquid)
before using it: SL/TP is not atomic with entry, fill prices are estimated,
and the CLI was measured at 24–51s per call — long enough to be disqualifying
on the default 1-minute timeframe.

This is an **MVP**: it runs end-to-end in safe simulation mode by default. Live
trading is gated behind an explicit interlock. See
[`docs/RUNNING.md`](docs/RUNNING.md) for what is implemented vs. intentionally
minimal before live use.

## Measured performance — read this before trading it

Tested on **real order flow**, 24 months (2024-08-10 → 2026-08-09), BTC/ETH/SOL,
15m bars, split into 8 sub-periods of ~91 days.

**No signal showed predictive power.** Conditional forward returns across nine
signal conditions: nothing reached `|t| > 2` on any symbol. Backtests are
negative at every configuration tested (best case 410 trades, 22.2% win rate,
profit factor 0.38).

Two findings worth knowing before changing anything:

- **CVD is read as mean-reverting.** Positive delta preceded *negative*
  forward returns in 8 of 8 sub-periods on BTC and SOL. The default setups
  (`liquidity_sweep_choch`, `compression_breakout`) confirm a long only when
  delta is negative, and a short only when it is positive. `maya/agents/flow.py`
  uses the same reading. The old momentum confirmation (`cvd_1m > 0` for a
  long) remains as the `*_cvd_flip` setups and stays off unless
  `MAYA_CVD_FLIP_SETUPS_ENABLED=true`.
- **The effect is ~1 bps against ~10 bps of round-trip taker cost**, and it is
  what makers earn and takers pay. Capturing it needs post-only limit entries,
  not market orders.

Do not tune thresholds or add indicators to fix this — nine factors have been
measured and none discriminate. The measured sign is what the default setups
use. Maker execution was tested and lost to adverse selection
(`maker_cvd_reversion` in the table). The registered `cvd_flip` hypothesis,
which would put the legacy momentum sign back through the research harness,
has not been run.

## Results: what has been tested since

Every new idea goes through the research harness (`python -m maya.research`),
which records each test in a registry. A hypothesis passes only with at least
100 trades, a mean return above zero after costs, a positive mean in at least
6 of 8 sub-periods, and a t-stat above a threshold that rises with every test
run. A pass then has to hold on the newest 120 days, which are read once.

| Hypothesis | Trades | Net after costs | Corrected t-stat | Holdout | Result |
|---|---|---|---|---|---|
| `cvd_follow_baseline` | 175377 | −10.27 bps | −117.98 | — | FAIL |
| `cvd_reversion_baseline` | 175377 | −9.73 bps | −111.70 | — | FAIL |
| `cvd_reversion_strong` | 61054 | −9.51 bps | −73.72 | — | FAIL |
| `cvd_reversion_strong_maker` | 36798 | −3.59 bps | −21.30 | — | FAIL |
| `cvd_reversion_strong_hold4_maker` | 36797 | −2.86 bps | −8.82 | — | FAIL |
| `cvd_reversion_strong_hold16_maker` | 36789 | −3.28 bps | −4.91 | — | FAIL |
| `cvd_reversion_extreme_hold4_maker` | 1264 | −3.90 bps | −3.43 | — | FAIL |
| `cvd_reversion_strong_1h_maker` | 2824 | −1.86 bps | −1.74 | — | FAIL |
| `cvd_reversion_strong_1h_hold4_maker` | — | −4.77 bps | −2.16 | — | FAIL |
| `mean_revert_setups_15m` | 252 | −8.58 bps | −1.20 | — | FAIL |
| `maker_cvd_reversion` | 169 | −16.47 bps | −2.15 | — | FAIL (adverse selection) |
| `ts_mom_sma48_1h_hold24_taker` | 1821 | −8.52 bps | −1.02 | — | FAIL |
| `ts_mom_sma168_1h_hold24_taker` | 1806 | −12.60 bps | −1.50 | — | FAIL |
| `ts_mom_ret168_1h_hold24_taker` | 1803 | −10.03 bps | −1.21 | — | FAIL |
| `donchian_breakout_48_1h_hold24_taker` | 844 | −18.03 bps | −1.48 | — | FAIL |
| `xs_mom_ret24_1h_hold24_taker` | 607 | −8.62 bps | −1.57 | — | FAIL |
| `atr_compress_breakout_1h_hold12_maker` | 105 | −4.34 bps | −0.18 | — | FAIL |
| `funding_carry_8h_maker` | 3369 | −0.52 bps | −0.15 | — | FAIL |
| `funding_extreme_carry_8h_maker` | 925 | −6.91 bps | −1.05 | — | FAIL |
| `atr_compress_breakout_15m_hold48_maker` | 517 | +2.56 bps | +0.24 | — | FAIL (t / sign) |
| `ts_mom_ret720_1h_hold168_taker` | 246 | +62.83 bps | +1.10 | — | FAIL (t / sign) |
| `fade_donchian_48_1h_hold24_taker` | 844 | −1.97 bps | −0.16 | — | FAIL |
| `ts_mom_ret720_1h_hold168_maker` | 156 | +130.71 bps | +1.89 | — | FAIL (closest; t) |
| `ts_mom_funding_align_720_168_maker` | 66 | −16.84 bps | −0.16 | — | FAIL |
| `baseline_1m_setups` | | | | | not run |
| `mtf_bias_filter` | | | | | not run |
| `cvd_flip` | | | | | not run |
| `trail_1r_after_2r` | | | | | not run |
| `kronos_small_15m` | | | | | not run (needs Kronos) |
| `mtf_15s_trigger` | | | | | blocked: needs trade-level history |

**Thirty-two research tests run; zero passes; holdout unused.** CVD scalping
and short-horizon momentum lose to fees. Monthly TS momentum on Binance
(`ts_mom_ret720_1h_hold168_maker`) has a positive point estimate (~+131 bps
net) but **fails the Bonferroni t-gate**. Funding on BTC/ETH/SOL is too small
vs costs.

### Hyperliquid venue (`--source hyperliquid`)

Research candles now load from `api.hyperliquid.xyz` (`candleSnapshot` /
`fundingHistory`). Public retention is ~7 months of 1h bars (not 24 months).
HL fee presets: `hl_sdk` ≈ 6 bps RT (no builder), `hl_mm` ≈ 26 bps RT (builder
cap). Closest HL run: `hl_ts_mom_sma48_1h_hold24_sdk` **+29.4 bps net**, t
+2.11 — still FAIL. MetaMask builder fees wipe the same signal
(`hl_ts_mom_ret168_1h_hold24_mm` −2.6 bps). No HL pass; holdout unused.

### Daily / weekly literature edges (`--source robotwealth`)

Robot Wealth Binance USD-M **daily** panel (2019-09 → 2024-02, 264 perps).
External surveys (e.g. Treo: 0/114 minute and 0/900 hour settings passed after
fees) say only slow multi-coin / funding approaches survive. Measured here:

| Hypothesis | Trades | Net | t | Sign | Result |
|---|---:|---:|---:|---:|---|
| `xs_funding_rank_weekly_taker` | 191 | +2.7 bps | +0.09 | 5/8 | FAIL |
| `btc_trend_mom_daily_taker` | 120 | +142 bps | +1.81 | 4/8 | FAIL |
| `breakout_20d_daily_taker` | 226 | **+190 bps** | +1.77 | **6/8** | FAIL (t-gate) |
| `spot_perp_funding_carry` | — | — | — | — | blocked (needs spot) |

**Thirty-five research tests; zero passes; holdout unused.** Best point
estimate is daily Donchian breakout, still below the Bonferroni t threshold
(~3.2 after this many tests). There is **no 2010 price history in this repo**
(crypto perps begin ~2019); `tools/sim_results.json` is a Monte Carlo of
assumed win rates, not Hyperliquid testnet fills. README still records the
HL SDK path as **not run against the venue**.

What was added alongside the harness, all off by default unless noted:

- Risk defaults for a system that has not passed the research gates: 0.5% of
  equity per trade, hard cap 1% or $20 (the smaller one), 3% daily loss, 6%
  weekly loss, 5x leverage. Live mode refuses equity under $100. Ten trades a
  day and a 10x notional cap are unchanged.
- A stop that locks in breakeven plus fees after +3R. On. A trailing stop
  measured in the trade's own stop distance is available and off.
- A lesson saved for every losing trade, and a veto once 20 or more similar
  trades won under 20% of the time. On.
- A 15m bias filter and a 15-second order-flow trigger.
- Default setups confirm with mean-reverting CVD. The legacy momentum
  confirmation is the `*_cvd_flip` setups, and it is off.
- Post-only entry simulation for paper and backtest runs.
- A Kronos forecast as one more input to the signal agent.
- A Hyperliquid testnet broker on the official SDK. Not yet run against the
  venue.

Details for each are in [`docs/RUNNING.md`](docs/RUNNING.md).

## Roadmap

Open, in the order they should happen:

1. Download the data and run the runnable hypotheses. Record every result.
2. Run `python -m maya.check_hyperliquid --smoke` on Hyperliquid testnet and
   fix whatever the first real responses show.
3. Get trade-level history so `mtf_15s_trigger` can be tested.
4. Install Kronos and run `kronos_small_15m`.
5. Add a position monitor for the Hyperliquid SDK path, so exits are booked
   at the real fill price.

Not before real money:

- At least one hypothesis passes the corrected threshold and the holdout,
  after costs.
- Testnet results match the simulator within a small tolerance.
- At least four weeks of paper trading with no risk-limit breach.

If nothing passes, the premise needs changing. Tuning thresholds until
something passes is not a result.

> ⚠️ **Disclaimer:** Algorithmic trading involves substantial risk of capital loss. The code here runs and can place real orders, and nothing in it has been shown to be profitable.
