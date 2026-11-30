# Running the Maya Agent

This is the runnable LangGraph implementation of the architecture in
[`MAYA_TRADING_SYSTEM_SPEC.md`](MAYA_TRADING_SYSTEM_SPEC.md). It implements the
seven layers as a LangGraph state graph and runs end-to-end.

> ⚠️ **Read this first.** This is an MVP, not a production money-ready bot. The
> spec itself estimates 6–9 months to a scaled live system. The defaults here
> are deliberately safe: **simulation mode, no API keys, no real orders.** Live
> trading is gated behind an explicit interlock. Never point this at real funds
> until you have backtested and paper-traded a *proven* edge.

## Install

```bash
python -m pip install -r requirements.txt
```

(`ccxt` and `anthropic` are only imported when you actually use real-exchange or
LLM modes, so simulation runs even without them.)

## Check a machine before running it (`python -m maya.selfcheck`)

```bash
python -m pip install -r requirements.txt pytest ruff
python -m maya.selfcheck            # about a minute; --quick skips the tests
```

It prints PASS/FAIL per check and ends with `READY` or `NOT READY` (exit code
0 or 1). It works on Windows, macOS and Linux, and it is offline: no keys, no
orders, no network. It checks:

- the Python version, and that every package imports. On Windows, `xxhash`
  is checked by name, because Smart App Control once blocked its DLL and
  nothing that loads LangGraph could start;
- the test suite and lint;
- a 200-candle sim run and the scripted demo trade, which goes through
  signal, strategy, risk, execution and journal;
- that the research harness loads its hypotheses;
- what a plain `python -m maya` in this folder would start as, read from
  `.env`. Only the mode, the venue and the *names* of secrets that are set
  are printed, never their values. A `.env` that is in live mode and armed
  is flagged.

The sim and demo runs happen in a throwaway folder with every inherited
`MAYA_*` and key variable removed. The journal restores risk state on the next
start, so sim trades written to this folder's `maya_journal.db` would leak into
a real run, and a local `.env` must not be able to turn a check live.

A `READY` means the software works on this machine. It says nothing about the
strategy: no setup has passed both research and holdout (README, "Results").

### Then, on the venue (read-only)

```powershell
# Windows PowerShell; on macOS/Linux use: MAYA_MODE=testnet MAYA_VENUE=hyperliquid python -m maya.check_metamask
$env:MAYA_MODE="testnet"; $env:MAYA_VENUE="hyperliquid"; python -m maya.check_metamask
Remove-Item env:MAYA_MODE, env:MAYA_VENUE
```

`check_metamask` never places or cancels anything. `check_hyperliquid` (the
SDK route) is **not** purely read-only: before it reports, it closes any open
position it finds without a stop. Run it only when that is what you want.

## Quick start (simulation, no keys)

```bash
python -m maya
```

Runs the full pipeline on synthetic order-flow data and prints a performance
summary. Because the strategy uses conservative gates (1:4–1:5 R:R, confluence
≥ 7), it will often take **no trades** on random noise — that is realistic
behaviour for a selective order-flow system, not a bug.

## See a trade flow through every layer (demo)

```bash
MAYA_SCENARIO=true MAYA_MAX_CANDLES=0 python -m maya
```

This replays a scripted, textbook **liquidity-sweep** setup through the
*unmodified* strategy and risk logic so you can watch the
signal → strategy → risk → execution → journal path end-to-end:

```
Trade intent: short liquidity_sweep_choch @ 66800.00 score=7 (...)
[PAPER] OPEN  short BTCUSDT entry=66800 SL=67388 TP=63700
[PAPER] CLOSE short BTCUSDT @ 63700 (take_profit)
Trade closed: liquidity_sweep_choch win pnl=25.77
```

## Run modes

Set `MAYA_MODE` (or edit `.env`, copied from `.env.example`):

| Mode | Data | Orders | Keys needed |
|---|---|---|---|
| `sim` (default) | synthetic | simulated | none |
| `paper` | real Binance | simulated | Binance (read) |
| `testnet` | Binance testnet | real sandbox orders | Binance testnet |
| `live` | real Binance | **REAL MONEY** | Binance + interlock |

`live` mode refuses to start unless `MAYA_LIVE_CONFIRM=I_UNDERSTAND_THE_RISK`
and API credentials are present. Use a key with **futures permission only, no
withdrawals, IP-whitelisted** (spec section 11).

## Connecting to Binance Futures testnet

1. Log in to https://testnet.binancefuture.com with GitHub.
2. Generate an API key/secret under API Management, with Futures permission.
3. Put them in `.env`:
   ```
   MAYA_MODE=testnet
   BINANCE_API_KEY=...
   BINANCE_API_SECRET=...
   ```
4. Before running the full agent, sanity-check the connection on its own —
   this makes **no trades**, it only reads:
   ```bash
   python -m maya.check_connection
   ```
   It verifies your keys, clock sync, USDT balance, symbol price, one-way vs.
   hedge position mode, and whether the exchange already has an open
   position/order you don't know about. Fix anything it flags before running
   the agent itself.
5. `python -m maya` now runs the same check automatically at startup for
   `paper`/`testnet`/`live`, and **refuses to start** if it fails or if the
   exchange shows state Maya has no local record of (spec section 8.4 — never
   auto-resolve a mismatch, always require a human to look at it).

## Trading Hyperliquid via the MetaMask Agent Wallet (`MAYA_VENUE=hyperliquid`)

Maya can route orders through a **self-custodial MetaMask agent wallet**
instead of a Binance API key. Understand the substitution first:

> **A MetaMask wallet cannot trade Binance.** Binance is a centralized venue
> authenticated with an API key/secret against a Binance-held balance; a
> MetaMask wallet is on-chain and self-custodial. Selecting this venue does
> not "connect MetaMask to Binance" — it moves execution to **Hyperliquid
> perpetuals**, which is what the MetaMask Agent Wallet CLI actually
> supports. Layers 2-4 (signals, setups, confluence, risk) are unchanged and
> venue-agnostic; only the broker swaps.

### Setup

```bash
npm install -g @metamask/agent-wallet@latest   # provides the `mm` CLI (v7.1+, Node 22.18+)
npx skills add metamask/agent-skills           # agent-facing skill docs
mm doctor                                      # CLI version + session health

mm login                                       # browser / QR — interactive, do this yourself
mm init --wallet server-wallet --mode guard    # server-held keys + Guard policy
mm wallet create --name maya-agent --trading-mode guard
```

> **Rehearse on mainnet with a dry run, not on testnet.** MetaMask's perps
> guide (Sep 2026) states that Hyperliquid's testnet "can't currently be
> funded through Agent Wallet's funding path". The testnet funding steps
> below are kept for reference, but they will not get you a funded testnet
> account. Use `MAYA_PERPS_DRY_RUN=true` instead (see "Rehearsal mode").

**Funding is a two-step process, and the first step is off-CLI.**
`mm perps deposit` bridges USDC *from the wallet's on-chain balance* into the
Hyperliquid sub-account — it cannot conjure funds. A newly created wallet
reports `{"totalValue": "0", "chains": []}`, so the deposit fails with nothing
to send. You must first get testnet USDC onto the wallet address on **Arbitrum
Sepolia** (chain `eip155:421614`, the testnet default for `--source-chain-id`)
from a faucet, then:

```bash
mm wallet address                                     # confirm the destination
mm wallet balance                                     # must be non-zero first
mm perps deposit --amount <USDC> --network testnet --dry-run   # preview
mm perps deposit --amount <USDC> --network testnet             # approve on mobile
```

`server-wallet` mode keeps the private keys on MetaMask's side, so **there is
no seed phrase** — that is the design. Only `--wallet byok` has a local BIP-39
mnemonic.

### Guard mode vs. an unattended bot

A freshly created Guard-mode wallet comes with `outflow_limits_usd:
rolling_24h: 0` and empty allow/block lists, and MetaMask's docs state you are
"prompted to set the limit on your first transaction". Guard mode requires
human approval for malicious transactions, risky contracts, anything outside
the allowlist, **and for raising the outflow limit** — delivered as a MetaMask
Mobile push notification or an email link.

That is a real conflict with an autonomous agent: Maya has no way to answer a
push notification at 3am, and MetaMask's documentation does not describe an
unattended-approval path. In practice:

- The **first** `mm perps deposit` will need you to approve it by hand and set
  an outflow limit. That is a one-time, human-in-the-loop step — fine.
- If a later order trips a policy rule, it will **block until approved**, and
  from Maya's side that looks like a very slow call and then a timeout with
  order state *unknown*.

Beast mode removes the allowlist friction (malicious transactions are still
blocked) at the cost of the Guard protections. Neither choice is obviously
right: Guard risks stalled orders, Beast risks unreviewed ones. Decide
deliberately rather than by default, and prefer Guard while on testnet where a
stall costs nothing.

Then rehearse against mainnet. Nothing is signed or submitted:

```bash
export MAYA_VENUE=hyperliquid MAYA_MODE=live MAYA_PERPS_DRY_RUN=true
export MAYA_LIVE_CONFIRM=I_UNDERSTAND_THE_RISK   # still required: the interlock stays on
python -m maya.check_metamask    # prints your agent wallet address
export MAYA_MM_EXPECTED_ADDRESS=0x...            # pin it (see below)
python -m maya
```

### Rehearsal mode (`MAYA_PERPS_DRY_RUN=true`)

Every entry Maya decides on goes to the real venue as
`mm perps open --dry-run` and `mm perps quote`. Hyperliquid validates and
prices the order (size precision, leverage limit, the $10 minimum, tick
size), but the order is never signed or submitted. Maya then tracks the
position locally exactly as paper mode does, and the candle loop executes
SL/TP. The venue position monitor is off, because the venue is flat by
design. Logs read `[MAINNET DRY-RUN] WOULD OPEN ...` / `WOULD CLOSE ...`.

The quote also gives a second opinion on the liquidation guard. If the
venue's own `estimatedLiquidationPrice` falls before the stop, the rehearsal
refuses the entry and logs it.

What a dry run cannot test is the part after submission: fills, resting
orders, the SL/TP `modify`, and real closes. Those need real trades. Use
minimum-size mode for them.

### Minimum-size mode (`MAYA_PERPS_MIN_SIZE=true`)

Every Hyperliquid order is sized at the venue's **$10 minimum notional**
(targeting $10.50, size rounded *up* to the market's precision so it never
lands under $10) instead of `MAYA_SIZING_MODE`. The whole real lifecycle runs:
signing, fill or resting entry, SL/TP attach, venue-side exits, and the
monitor's reconciliation. The money at stake is tiny. On the scripted BTC
setup that is 0.00016 BTC (about $10.69), where a stop-out costs about $0.06
plus fees. At 20x it locks about $0.53 of margin.

Every other risk check still applies: R:R, ROI on margin, the liquidation
guard, daily limits. The suggested path from here is:

1. `MAYA_PERPS_DRY_RUN=true`: the venue validates every order, nothing is signed.
2. `MAYA_PERPS_MIN_SIZE=true` with a small deposit: real orders at $10.
3. Normal sizing, only once the journal matches the Hyperliquid UI trade for trade.

The live interlock (`MAYA_LIVE_CONFIRM`) is deliberately still required with
`MAYA_MODE=live`. A dry run that loses its `MAYA_PERPS_DRY_RUN` line through
a config mistake must not quietly trade real money.

### MetaMask's perps guidance, and how Maya applies it

These come from MetaMask's "9 key tips for trading perps" (Agent Wallet
early-access email, Sep 2026):

| MetaMask's tip | In Maya |
|---|---|
| Fund first; orders below **$10 notional are rejected** | The broker refuses sub-$10 orders before calling the CLI; `MAYA_PERPS_MIN_SIZE=true` trades at exactly that floor |
| Quote or dry-run before opening | `MAYA_PERPS_DRY_RUN=true` does both for every entry |
| Say "limit" explicitly; no price means a market order | `MAYA_PERPS_ORDER_TYPE=limit` by default, always passed explicitly |
| Cap slippage on **both** ends | `--max-slippage-bps` on market entries, normal closes, and the emergency close (the last was missing) |
| SL/TP is a separate `modify` step, or the position stays naked | Attached right after a confirmed fill; unwound if the attach fails; resting entries cancelled |
| **Only the deposit is checked** by Guard Mode; opening, modifying and closing positions are not, at any size | MetaMask applies no limit to Maya's order size. Maya's own hard limits (`RiskLimits`) and the liquidation guard are the only ones |
| Sign in the same way every time: Google, email and Mobile QR each give a **different wallet** | `MAYA_MM_EXPECTED_ADDRESS` pins the wallet; the preflight refuses any other |
| Scope HIP-3 DEXs on purpose; reads default to the main DEX | The startup check reads positions with `--all-dexes`, so nothing hides on a HIP-3 DEX |
| Rehearse with quotes and dry runs, not testnet | See "Rehearsal mode" above |

`check_metamask.py` is the Hyperliquid counterpart to `check_connection.py`:
read-only, verifies the CLI is installed and authenticated, that the
sub-account has collateral, and that the venue shows no position/order Maya
has no record of (the same spec §8.4 gate). `python -m maya` runs it
automatically at startup and refuses to start if it fails.

### What is proven, and what is not

The command surface (`mm perps open/close/modify/positions/balance`, the
`--json` envelope, `--network testnet`) was read from `mm --help --json`
against CLI v6.0.0, and `tests/test_metamask_broker.py` pins the argv Maya
builds and its failure handling (53 tests as of the v7.1 update).

Every payload the broker parses has now been captured verbatim from a live
authenticated testnet session and is pinned as a fixture in
`tests/test_metamask_broker.py`. **Doing that found a real bug**: the balance
parser was looking for `accountValue`/`equity`/`totalEquity`/`withdrawable`/
`available`/`balance`, and the CLI emits none of them — the real field is
`totalBalance`. It would have returned `0.0` on a funded account and seeded
the risk manager with a $0 equity, silently. Confirmed shapes:

```json
perps balance   {"venue":"hyperliquid","totalBalance":"0","spendableBalance":"0.0",
                 "withdrawableBalance":"0.0","marginUsed":"0","unrealizedPnl":"0.00", ...}
perps positions []            // a BARE array, not {"positions": [...]}
perps orders    []
perps markets   [{"symbol":"BTC","maxLeverage":40,"sizeDecimals":5,
                  "markPrice":"64849.0","fundingRate":"-0.0000693105", ...}]
```

Every numeric field arrives as a **string**. Two things follow from the market
payload: `sizeDecimals` is now read from the venue instead of assumed (cached
per symbol, so it stays off the per-order path), and `maxLeverage: 40` confirms
20x is within Hyperliquid's limit for BTC.

**Order construction is venue-validated.** `mm perps open --dry-run` with
exactly the argv the broker builds returned:

```json
{"venue":"hyperliquid","symbol":"BTC","status":"prepared",
 "averagePrice":"66800","filledSize":"0.00599"}
```

`mm perps quote` on the same order independently confirms the sizing math —
`notional: "400.13"` for $20 of margin at 20x — and reports
`estimatedLiquidationPrice: "70140"`, a 5.0% adverse move against a 0.70% stop.

**Fee rate (superseded — see "Fees: what a trade really costs").** The quote
reports `feeRate: 0.00015`: Hyperliquid's 1.5bps *maker* rate. This was first
used as the whole per-side cost, which left out the taker rate on trigger
exits and MetaMask's builder fee on every leg. Fees are now charged leg by leg
from `maya/fees.py`, and the real `feeRate`/`builderFeeBips` are read from
`mm perps quote` at startup. Funding is also charged **hourly** on Hyperliquid, not
8-hourly as the simulator assumed.

### CLI v7.1 update (October 2026)

The broker was re-checked against `@metamask/agent-wallet` **v7.1.0**, by
reading the per-command `mm <cmd> --help --json` output, the CLI's changelog,
and its result-mapping code, and by running the CLI signed out. No perps
command or flag Maya uses changed between v6.0.0 and v7.1.0. The re-check
still found six problems in how Maya drove the CLI:

1. **A resting limit entry was left on the book with no stop.** With the
   default `MAYA_PERPS_ORDER_TYPE=limit`, an entry that does not cross the
   book comes back `status: "resting"`, which means no position exists yet.
   The follow-up `perps modify --sl --tp` then failed, the "unwind" `close`
   found nothing to close, and the limit order **stayed live**. If it filled
   later, it was a naked position Maya didn't know about. The broker now reads
   `status` (`filled` / `resting` / `submitted` / `rejected`). For a
   non-filled entry it polls positions for `MAYA_PERPS_LIMIT_FILL_TIMEOUT_S`,
   then cancels by `orderId` (`mm perps cancel`, new in this integration), then
   reads positions once more. A fill that landed during the cancel, whole or
   partial, gets its SL/TP at its real size. If the cancel fails, a `CRITICAL`
   log names the order id to cancel by hand.
2. **`ok: true` with `status: "rejected"` was counted as a success.** The
   venue can reject an order the wallet signed. Maya would then have tried to
   attach SL/TP and recorded a phantom position. It now returns `False`.
3. **Errors were read from the wrong stream.** Observed on v7.1.0: failures
   print the `{"ok": false, "error": {"code", "message", "hint"}}` envelope to
   **stderr** and leave stdout empty. Maya only parsed stdout, so every error
   reached the log as "produced no output". `MMError` now carries the CLI's
   `code` (`AUTH_FAILED`, `INSUFFICIENT_FUNDS`, ...) and its hint.
4. **Stream output broke parsing.** Once a command emits anything mid-run,
   for example a `{"_notice": {"kind": "AWAITING_MFA"}}` line while a Guard
   Mode approval is pending, the CLI switches to one JSON object per line,
   ending in `{"_summary": ...}` or `{"_error": ...}`. Maya parsed stdout as a
   single document, so an order that **succeeded** after an approval was
   reported as "non-JSON output". Both forms are now handled, and MFA
   notices are logged with their polling id.
5. **Telemetry made calls hang.** The CLI sends Segment/Sentry analytics
   *after* printing its result. With analytics enabled and its endpoint
   unreachable, `mm perps balance` printed its answer and then **hung for
   over 100s** until killed. With `MM_TELEMETRY_DISABLED=1` the identical
   call took **1.7s**. Maya now disables telemetry for the `mm` subprocess
   (`MAYA_MM_TELEMETRY=true` re-enables it). Separately, a call that times
   out *after* printing a conclusive result now uses that result instead of
   reporting the order state as unknown.
6. **No wallet-job timeout was passed.** Signing commands (open, close,
   modify, cancel) now pass `--wallet-timeout` (`MAYA_MM_WALLET_TIMEOUT_S`,
   default 90, CLI cap 600). The CLI therefore gives up on a stalled approval
   and says so before Maya kills the process. Settings refuse a
   `MAYA_MM_TIMEOUT_S` that is not longer than the wallet timeout.

New uses of the CLI:

- **Real fills in the journal.** The engine records the venue's
  `averagePrice` and `filledSize` instead of the planned entry and size.
  Market-order slippage and partial limit fills now show up in PnL and R.
- **`mm doctor` preflight.** `check_metamask` runs it first. It needs no
  session and reports the CLI version (warns below v7), `authenticated`, and
  `initialized`. MetaMask's own docs say to confirm both before any wallet
  operation. CLIs without `doctor` fall back to `mm auth status`.
- **Trading mode.** `mm wallet trading-mode get` is logged at startup, and
  running in Beast Mode on mainnet raises a warning.
- **MetaMask Pulse (optional).** `MAYA_PULSE_ENABLED=true` passes
  `mm pulse asset --hl-perps-market <coin>`, MetaMask's AI-written market
  summary, to the LLM veto as background context. It is cached for
  `MAYA_PULSE_TTL_S`, including failures, so the slow call stays off the
  per-candle path. It is used only when `MAYA_LLM_ENABLED=true`. It is
  context, not a signal: nothing here measures it as predictive.

One addition is venue-agnostic: the risk manager now **rejects a trade whose
stop sits beyond the estimated liquidation price**. Such a stop never fires,
because the venue liquidates first and keeps the whole margin. That is the
one way a trade could lose more than its sized risk. The estimate is
`1/leverage − 1.25%` maintenance margin (Hyperliquid's BTC figure, the more
conservative of the two venues), and the stop must sit within 80% of that
distance. At the default and maximum 10x, stops wider than 7% are refused.

What is **still** unverified, and cannot be until the sub-account holds funds:

- **A signed, filled order.** `--dry-run` validates and prepares; nothing has
  been signed or filled through Maya. The `filled`/`resting` result shapes and
  the populated position row (`symbol`, `side`, absolute `size`,
  `entryPrice`, `liquidationPrice`) now come from the v7.1.0 CLI source
  rather than guesswork. They have still never been observed live. The test
  fixtures built from them are labelled as such.
- **`mm wallet trading-mode get` and `mm pulse`** were only seen returning
  `AUTH_FAILED` (signed out). Their success shapes come from the source, and
  both are informational only.

Treat it as `RUNNING.md` treats the WebSocket feed: verified logic, minimal
venue hours. Testnet first.

### Caveats that differ from the Binance path

- **SL/TP is not atomic with entry.** `mm perps open` has no stop-loss or
  take-profit flag (still true in v7.1); protection is attached by a second
  `mm perps modify` call, and only once a position exists — a resting limit
  entry is waited on, then cancelled if it has not filled. Between the two the position is live and unprotected. The broker
  treats a failed attach as fatal and immediately closes the position — but
  if *that* close also fails it logs `CRITICAL` and you have a naked
  position to handle by hand. This is strictly weaker than the Binance path,
  where the stop goes on in the same burst as the entry.
- **Exit prices are estimated.** The `mm` CLI exposes no fills/trade-history
  command, so when the venue fills an SL/TP the real exit price and fee
  cannot be read back. `PositionMonitor` journals the SL/TP level instead
  and logs a warning. **Journal PnL on this venue is approximate** —
  reconcile against the Hyperliquid UI before trusting the metrics.
- **Market data still comes from Binance.** The data layer polls Binance's
  public klines endpoint (no keys needed) while orders execute on
  Hyperliquid. The two BTC prices track closely but are not identical, so
  entries and stops computed off Binance candles carry a small basis error
  against the venue actually filling them. On 1m scalping with tight stops
  that is not negligible.
- **Latency — measured, and it is disqualifying at 1m.** `mm auth status`
  (the cheapest possible command: unauthenticated, no signing, no order) was
  timed at **24s, 38s and 51s** over three consecutive subprocess calls on
  this machine. An actual `mm perps open` adds wallet signing and venue
  round-trips, and opening a Maya position costs *two* calls (open, then
  modify to attach SL/TP). That is comfortably longer than the 1-minute
  candle the decision was made on — the order lands after the setup it was
  based on has already expired. Guard mode can block on human approval on
  top of that. `MAYA_MM_TIMEOUT_S` (default 120) bounds the wait, and a
  timeout leaves order state genuinely *unknown* and is logged as such; the
  broker also logs a warning for any call over 10s.

  *Update (v7.1):* some of that latency was probably the CLI's analytics
  flush rather than the work itself. With telemetry disabled (now Maya's
  default) a signed-out call returned in 1.7s, against a 100s+ hang with it
  on, in an environment where the analytics endpoint was unreachable.
  Re-time `mm perps positions` on your own machine before deciding. The
  structural points (two calls per entry, Guard Mode approvals) still stand.

  **This is the strongest argument against running Maya's 1m scalping
  strategy through this transport.** If you want Hyperliquid, the native
  Hyperliquid API with a locally-signing agent wallet gives sub-second
  placement, atomic SL/TP and real fill history. If you want the `mm` CLI,
  raise `MAYA_TIMEFRAME` to something where tens of seconds of execution
  delay is noise (15m/1h) rather than the dominant term.
- **Size precision.** `MAYA_PERPS_SIZE_DECIMALS` defaults to 5, correct for
  BTC. Check `mm perps markets` before trading any other symbol — Hyperliquid
  rejects orders with too many size decimals.

### Settings

| Env var | Default | Meaning |
|---|---|---|
| `MAYA_VENUE` | `binance` | `binance` or `hyperliquid` |
| `MAYA_PERPS_ORDER_TYPE` | `limit` | `limit` enters at `intent.entry_price`, preserving planned R:R; `market` fills now and changes it |
| `MAYA_PERPS_SIZE_DECIMALS` | `5` | Venue size precision (BTC = 5) |
| `MAYA_PERPS_MAX_SLIPPAGE_BPS` | `50` | Slippage cap for market orders/closes |
| `MAYA_MM_TIMEOUT_S` | `120` | Per-`mm`-call process timeout; must exceed the wallet timeout |
| `MAYA_MM_WALLET_TIMEOUT_S` | `90` | `--wallet-timeout` on signing commands (CLI max 600) |
| `MAYA_MM_TELEMETRY` | `false` | `true` lets the CLI send analytics (can add long hangs) |
| `MAYA_PERPS_LIMIT_FILL_TIMEOUT_S` | `15` | How long a resting limit entry may wait for a fill before it is cancelled |
| `MAYA_PERPS_FILL_POLL_S` | `3` | Position poll interval while waiting |
| `MAYA_PERPS_DRY_RUN` | `false` | Rehearsal: validate and quote every order on the venue, never sign or submit |
| `MAYA_PERPS_MIN_SIZE` | `false` | Size every order at Hyperliquid's $10 minimum (~$10.50) |
| `MAYA_MM_EXPECTED_ADDRESS` | *(blank)* | Agent wallet Maya must trade from; any other refuses to start |
| `MAYA_FEE_MAKER_BPS` / `MAYA_FEE_TAKER_BPS` | venue tier 0 | Exchange fee per leg; read from `mm perps quote` when blank |
| `MAYA_BUILDER_FEE_BPS` | `10` on Hyperliquid | MetaMask's builder fee per leg; read from `mm perps quote` when blank |
| `MAYA_MIN_NET_RR` | `2.5` | Minimum R:R *after* the round trip |
| `MAYA_MAX_FEE_SHARE` | `0.20` | Maximum share of the target move fees may take |
| `MAYA_PULSE_ENABLED` | `false` | Pass MetaMask Pulse market summaries to the LLM veto |
| `MAYA_PULSE_TTL_S` | `900` | Pulse cache lifetime, failures included |

`MAYA_MODE=testnet` maps to Hyperliquid testnet, `live` to mainnet. Live still
requires `MAYA_LIVE_CONFIRM=I_UNDERSTAND_THE_RISK`.

## Risk rules and small accounts

The hard limits live in `RiskLimits` in `maya/config.py`. Only a person edits
them, and the risk code imports no LLM.

| Limit | Value |
|---|---|
| Risk per trade | 3% of equity, and never more than $20 |
| Position notional | 10x equity |
| Leverage | 10x maximum, isolated margin |
| Trades per day | 10 |
| Daily loss | 10% of the day's starting equity, lifts the next UTC day |
| Weekly loss | 8% of the week's starting equity |
| Minimum R:R | 1:4, and at least 2.5 after fees |
| Fee gate | fees may take at most 20% of the move to target (target at least 5 round trips) |
| Equity floor | $50, or half the starting equity if that is smaller |

The weekly limit was not part of the change that raised the daily one, so it
is now the tighter of the two. A day that loses 8% or more halts trading until
the next week, and the 10% daily limit only acts alone when the week is
already in profit. Raise `WEEKLY_LOSS_LIMIT_PCT` if that is not what you want.

For a $10 account at 10x:

```bash
MAYA_START_EQUITY=10 MAYA_SIZING_MODE=risk_pct MAYA_RISK_PER_TRADE_PCT=3 \
MAYA_LEVERAGE=10 python -m maya
```

`risk_pct` sizes each trade as `(equity x 3%) / stop distance`, so a 0.5% stop
gives a $60 position and anything tighter than 0.3% is capped at $100.
Hyperliquid rejects orders under $10 notional, which a $10 account clears at
any stop tighter than 3%.

Fees are the hard part at this size. A $100 round trip costs about $0.10 at
Binance taker rates and up to $0.26 through MetaMask, against $0.30 of risk.
Maya logs a `fee drag` warning whenever a round trip costs more than 1% of
equity. The warning does not block the trade; the fee gate above is what
rejects trades that fees would eat.

### Profit protection

Every position has a stop from entry, and a stop only ever moves toward
profit. `ExecutionEngine._tighten_stop` is the one place a stop changes, and
it refuses any move that is not closer to profit.

- When a candle closes 0.6% in favour (`MAYA_PROFIT_LOCK_TRIGGER_PCT`), the
  stop moves to the entry price plus round-trip fees.
- By default nothing else happens. The trade runs to its target or back to
  the lock.

`MAYA_PROFIT_TRAIL_MODE` chooses what follows the lock:

| Mode | Behaviour |
|---|---|
| `off` (default) | Lock only, no trail. |
| `pct` | Trail `MAYA_PROFIT_TRAIL_PCT` percent (0.3) behind the best price. |
| `r` | Trail `MAYA_PROFIT_TRAIL_R` (1.0) times the trade's initial stop distance behind the best price, once a candle has closed `MAYA_PROFIT_TRAIL_START_R` (2.0) times that distance in profit. |

The first version trailed 0.3% by default. That contradicted the 1:4 entry
rule: with a 0.5% stop the target is 2% away, and a trade cannot travel that
far on 1m bars without a 0.3% pullback, so winners closed at a fraction of 1R
while losers stayed at a full 1R. `pct` is kept only so it can be compared.

The `r` trail scales with each trade, since one R is that trade's own stop
distance. It is unmeasured and off. `python -m maya.research run
trail_1r_after_2r` tests it against `baseline_1m_setups`, which uses the
lock-only default.

A move takes effect on the next bar.

### Lessons memory

Every losing trade writes a row to the `lessons` table in the journal: trade
id, setup, direction, a reason code and one sentence. The codes are
`fees_ate_profit`, `against_15m_trend`, `ran_out_of_time`, `stopped_fast`,
`stopped_out` and `closed_at_loss`.

Before each entry the `learning` node (Mentor) looks up past trades of the
same setup and direction whose confluence factors overlap by at least 75%.
With five or more such trades and a win rate under 20%, it drops the entry and
logs why. It runs before the risk layer, cannot approve or size anything, and
`MAYA_LESSONS_VETO_ENABLED=false` turns it off. Its effect on results has not
been measured.

## Hyperliquid testnet through the official SDK (`MAYA_HL_BROKER=sdk`)

A second way to reach Hyperliquid, beside the MetaMask `mm` CLI. It talks to
the venue directly with `hyperliquid-python-sdk`, so a call takes about as
long as an HTTP request. Its purpose is to test order handling on testnet.
It is not evidence that the strategy makes money.

**Verified on testnet only, never on mainnet.** Method names and signatures
were checked against hyperliquid-python-sdk 0.24.0, and the unit tests use a
stand-in venue. Run the smoke test below before anything else.

**Checked against the testnet (Nov 2026).** Read-only first: the info calls
the preflight makes (`user_state`, `all_mids`, `frontend_open_orders`, `meta`,
`spot_user_state`, `query_user_abstraction_state`). A **unified account**
holds its perp collateral as spot USDC, so its perp account value reads 0
while flat. The preflight now adds the spot USDC balance for such accounts;
before that, a funded account was reported as unfunded.

Then signed orders, 18–23 Nov 2026: the smoke test placed and cancelled an
order, and the multi-coin scanner opened and closed 14 trades with market
entries and stops and targets resting at the venue. That run found real
bugs: a refused close was journaled as a closed win, an unprotected HYPE
short was liquidated, and exit prices were read from the wrong fill. The
venue's own fill history showed about −$30 after fees while the journal
showed a profit. The fixes and their regression tests are listed in the
README ("Testnet run, 18–22 Nov 2026"). Trades journaled before those fixes
are not trustworthy; compare with the venue's fill history, not the journal.
Fourteen trades say the order path works. They do not say the strategy earns.

Set up:

1. Fund a Hyperliquid **testnet** account from the wallet you use in MetaMask
   (the testnet app has a faucet).
2. In the testnet app, create an **API wallet** for that account. An API
   wallet can place and cancel orders and cannot withdraw.
3. Put the API wallet's private key and your main account's address in `.env`.
   Never put the main wallet's key there.

```bash
pip install hyperliquid-python-sdk
```

```
MAYA_MODE=testnet
MAYA_VENUE=hyperliquid
MAYA_HL_BROKER=sdk
HL_API_WALLET_KEY=0x...        # the API wallet, not your MetaMask key
HL_ACCOUNT_ADDRESS=0x...       # your main account address
```

```bash
python -m maya.check_hyperliquid            # balance, mid price, open positions and orders
python -m maya.check_hyperliquid --smoke    # buy limit at half the mid, cancel, confirm nothing is left
python -m maya                              # run on testnet
```

**Testnet by default.** Mainnet is used only when all of these are set:
`MAYA_MODE=live`, `MAYA_LIVE_CONFIRM=I_UNDERSTAND_THE_RISK`,
`MAYA_HL_MAINNET=true` and `MAYA_HL_MAINNET_CONFIRM=I_UNDERSTAND_THE_RISK`.
With any one missing the broker stays on testnet, and live mode refuses to
start.

**Entry and stop are not atomic.** The entry is one request and the stop is
another, so for a moment after the fill the position has no stop at the
venue. What covers that window:

- If the stop is rejected, the position is closed at market at once and the
  trade is abandoned.
- A limit entry that rests is waited on for `MAYA_HL_ENTRY_TIMEOUT_S` (20)
  seconds and then cancelled. It is never left on the book.
- If the process dies inside the window, the next start finds the position
  with no stop and closes it. This is the one case where startup acts on a
  position by itself; a position that has a stop still stops the start with
  the usual state-mismatch error.
- Moving a stop places the new one before cancelling the old one.

**The testnet is not the real market.** It has its own thin order book and
its own price. Measured over six hours on 1m bars (Nov 2026), testnet BTC sat
between 4 and 136 bps under the mainnet price (median 92) and the gap moved a
median 5 bps a minute, 16 bps at the 95th percentile; ETH and SOL were
similar. Signals are built on real-market candles, so:

- With `MAYA_HL_TESTNET_PRICE_MAP=true` (the default) the entry, stop and
  target are multiplied by testnet mid / mainnet mid, read when the trade
  opens, and the fill is reported back on the signal's scale. Without it a
  long's stop lands above the testnet price and a short's entry never fills.
  If either price cannot be read, or they differ by more than 20%, the entry
  is skipped. The map is never applied on mainnet.
- A stop of 15 to 50 bps is the same size as the gap's own movement. A trade
  can be stopped on testnet while the real market never touched the stop, and
  the reverse. The journal follows the real-market candles; the Hyperliquid UI
  shows what the testnet did. They will disagree trade by trade. Testnet PnL
  says the orders work. It does not say what the strategy earns.

`MAYA_PERPS_ORDER_TYPE=market` is honoured on this path: the entry is an IOC
limit at the mid plus or minus `MAYA_PERPS_MAX_SLIPPAGE_BPS`, and what does
not fill at once is cancelled by the venue. A resting limit at the mid rarely
fills on the testnet book inside `MAYA_HL_ENTRY_TIMEOUT_S`.

**What is logged.** Every fill logs price, size, fee and latency next to the
price the paper broker would have assumed, with the difference in bps.

**Exits are booked at the venue's fill.** On close the broker reads this
trade's own exit fills (its stop, its target, or the market close it just
sent) and the engine journals that price, the venue's entry and exit fees,
and which trigger filled. If no fill is listed after a three-second wait,
the planned price and the fee model are booked and a warning is logged;
check the venue's fill history for those trades.

**Position monitor.** Signals come from real-market candles, but the stop
rests on the testnet book, so the venue's stop or target can fire with no
candle touching it. The `PositionMonitor` polls the venue every 5 seconds;
when it reads the position flat on two polls in a row it books the close
at the fill, cancels what is left of the stop/target pair, and updates the
risk manager at once. One failed or empty read never books anything. This
was found by reading the code after the Nov 2026 run and is tested against
the stand-in venue only; it has not yet run on testnet.

Market data still comes from Binance klines.

## Kronos forecast input (optional, off by default)

[Kronos](https://github.com/shiyu-coder/Kronos) is an MIT-licensed model
pre-trained on candlestick data. Maya uses it as one more reading that Iris
attaches to each signal, beside CVD and the volume profile. It is not an
agent and replaces nothing. Nothing in the strategy trades on it; it stays an
input until its hypothesis passes.

Set it up once (Kronos is not on PyPI):

```bash
git clone https://github.com/shiyu-coder/Kronos ~/Kronos
pip install -r ~/Kronos/requirements.txt
```

```bash
MAYA_KRONOS_ENABLED=true MAYA_KRONOS_REPO_PATH=~/Kronos python -m maya
```

The first forecast downloads `NeoQuasar/Kronos-small` and
`NeoQuasar/Kronos-Tokenizer-base` from Hugging Face.

How it works:

- When a 15m bar closes (`MAYA_KRONOS_TIMEFRAME`), the newest 256 closed bars
  (`MAYA_KRONOS_LOOKBACK`, at most 512) go to the model, which forecasts 4 bars
  ahead (`MAYA_KRONOS_PRED_LEN`). Three sampled paths are averaged at
  temperature 1.0 and top_p 0.9.
- The reading is `long` only if the forecast close beats the last close by
  more than the round-trip cost plus `MAYA_KRONOS_MARGIN_BPS` (5), `short` on
  the mirror, otherwise no direction.
- It lands on `SignalObject.kronos`. The risk layer never sees it.
- Forecasts are cached in `data/kronos_cache.db`, keyed by the exact input
  bars and settings, so a backtest computes each one once.
- If a forecast fails, the reading is dropped for that bar and the candle is
  processed as usual.

It runs on CPU when there is no GPU, which is slow; keep the lookback and
sample count modest.

`python -m maya.research run kronos_small_15m` tests it: one decision every
16 bars, hold 4 bars, taker costs. The CLI refuses to start if Kronos is not
installed, and a refusal writes no registry row.

Not verified: the loading code follows the Kronos README and has never been
run against the real model. Tests use a stand-in predictor.

## Chart drawings: what Maya sees

Maya draws what a discretionary trader would draw, mechanically, from closed
candles. The drawings appear on the dashboard and in `python -m maya.chart`.

- **Trendlines**: the best unbroken support line through recent swing lows and
  resistance line through swing highs. Anchors must be at least 10 bars apart,
  no close may cross the line between its first anchor and the previous bar,
  and the line must end near the traded range.
- **Formations between the two lines**: ascending, descending and horizontal
  channels; ascending, descending and symmetrical triangles; rising and
  falling wedges.
- **Patterns**: double top and bottom, head and shoulders and its inverse,
  and bull and bear flags. Each has a neckline, a measured-move target, and a
  status of `forming` or `confirmed`.
- **Fibonacci** retracements (0.236–0.786) and extensions (1.272, 1.618) on
  the window's major leg.
- **Breakouts**: the latest close crossing a trendline, a strong Atlas zone,
  or a confirmed pattern's neckline that the previous close had not crossed.
- **Atlas zones**: support and resistance zones with at least 2 touches, and
  the open position's entry, SL and TP.

```bash
python -m maya.chart --symbol BTCUSDT --timeframe 15m              # live, latest 200 closed bars
python -m maya.chart --symbol ETHUSDT --timeframe 1h --bars 300 --out eth.png --json eth.json
python -m maya.chart --timeframe 15m --start 2024-08-10 --end 2026-08-09   # from the cache
```

On the dashboard (`MAYA_API_ENABLED=true`), the **Chart** card draws the
agent's own candles. Use the timeframe chips to switch between the base
timeframe and each higher timeframe (`MAYA_HTF_TIMEFRAMES`). The data comes
from `GET /api/chart?tf=15m&bars=120`, which needs the token and is capped at
300 bars.

**These are readings, not signals.** No setup, desk agent or risk rule reads
them. They are computed only when the dashboard or the CLI asks, never on the
candle path, so they cannot change or slow trading. Pivots need 2 bars on each
side (the same rule as `technicals.swing_points`), so nothing here sees a turn
before it has happened. Tolerances scale with the window's median bar range,
so the same code reads 1m and 1d charts.

Whether a drawing predicts anything is measured separately:
`python -m maya.research run chart_breakout_15m`. That hypothesis trades a
15m close through a trendline or a confirmed neckline and holds for 4 bars,
with taker costs.

What is verified: the unit tests build each shape from invented prices, check
that confirmed pivots never move when new bars arrive, check that drawing
leaves the agent's state untouched, and cover the API route. One live BTC 15m
chart and one ETH 1h chart were checked by eye on 2026-11-17, which led to
the minimum anchor gap and the in-play rule. Not verified: the phone apps
don't show the chart yet, since only the web dashboard draws it, and none of
the drawings has been measured as predictive.

## Post-only entry simulation (paper, sim and backtest)

By default the paper broker fills every limit entry at once at the intent
price. That is the optimistic case. `MAYA_PAPER_ENTRY_MODE=post_only` rests
the order instead:

- It fills only if a later candle trades through the entry price (a touch is
  not enough), and then only with probability `MAYA_MAKER_FILL_PROBABILITY`
  (default 0.6, seeded by `MAYA_MAKER_SEED`).
- It waits `MAYA_MAKER_ORDER_TTL_CANDLES` candles (default 1), then is
  cancelled and counted as missed.
- A fill opens the position at the end of that candle. Stop and target are
  first checked on the next one.
- The trade counts towards the daily cap when it fills, not when the order is
  placed. No new setup is taken while an order rests.

Every order, filled or missed, is marked `MAYA_MAKER_ADVERSE_HORIZON_CANDLES`
candles after it was placed. `BacktestMetrics.maker` then reports placed,
filled, missed, the missed share, and the mean forward return of filled
against missed orders. A positive `adverse_selection_bps` means the orders
that did not fill went on to do better than the ones that did.

The 0.6 fill probability is an assumption. Candles cannot show queue
position, so this is a rough model of a resting order, not a book replay.
Real-order modes ignore the setting.

`maker_cvd_reversion` in the research harness runs the `cvd_flip` setups this
way with the `maker_filled` cost preset (2 bps a side, no second fill
haircut), and its report carries the missed share and adverse selection
figures as notes.

## Multi-timeframe layers (15m bias, 1m staging, 15s trigger)

Two optional layers sit around the existing 1m setups. Both are off by
default because neither has been measured.

| Setting | What it does |
|---|---|
| `MAYA_MTF_BIAS_FILTER_ENABLED=true` | A setup may only fire in the direction of the 15m bias. No bias, no trade. |
| `MAYA_MTF_15S_TRIGGER_ENABLED=true` | The entry also needs the last 15-second bar of the closing minute to confirm. |

**Bias (15m).** One value per closed 15m bar. `long` when the bar closed above
the session VWAP (reset each UTC day) and the confirmed swing structure is
`higher_highs`. `short` on the mirror. Otherwise `none`. The rule is in
`maya/signals/mtf.py` and has no thresholds. It needs `15m` in
`MAYA_HTF_TIMEFRAMES`, which is the default.

**Trigger (15s).** Binance kline streams stop at one minute (checked against
the `kline_<interval>` list the websocket feed already uses), so 15-second
bars are built from the `@aggTrade` ticks the websocket feed attaches to each
candle. Each bar carries buy volume, sell volume and delta from the trade
side flag. For a long, the trigger fires when the last 15s bar has positive
delta and its low stayed above the setup's stop; shorts mirror that.

Two limits to know:

- The trigger is evaluated when the 1m candle closes. It confirms the entry
  with the final 15 seconds of order flow and does not enter mid-minute.
- It needs ticks. Run with `MAYA_USE_WEBSOCKET=true`. On the REST feed or in
  a backtest there are no ticks, and with the trigger on no trade is taken.

**Testing them.** `python -m maya.research list` shows three hypotheses on 1m
bars: `baseline_1m_setups`, `mtf_bias_filter` and `mtf_15s_trigger`. The first
two run the real graph over 1m klines and are compared on the same data and
cost model. A 24-month 1m run over three symbols takes hours. The 15s
hypothesis is marked blocked and the CLI refuses it, because the kline cache
has no ticks and 15s bars are not reconstructed from 1m candles. It stays
untested until trade-level history is downloaded.

## Fees: what a trade really costs, and the fee gate

Every trade pays twice, once in and once out. On the MetaMask path it pays
two parties each time: Hyperliquid's exchange fee and MetaMask's **builder
fee**, which the Agent Wallet attaches to every open, close and TP/SL order.
Hyperliquid caps a perps builder fee at 0.1% (10bps). MetaMask's actual figure
is set per wallet, and `mm perps quote` reports it as `builderFeeBips`.
Maya reads it at startup (see "Fee calibration" below) and assumes the cap
until then.

| Venue | Entry (limit, maker) | Exit (stop/target, taker) | Round trip |
|---|---|---|---|
| Hyperliquid via MetaMask (builder fee at the cap) | 0.015% + 0.10% | 0.045% + 0.10% | **0.26%** |
| Hyperliquid direct (no builder fee) | 0.015% | 0.045% | 0.06% |
| Binance USD-M | 0.02% | 0.05% (stop) / 0.02% (TP) | 0.07% |

Hyperliquid TP/SL orders are trigger-market orders, so every exit through
them pays the taker rate. **Maya used to charge 0.015% per side on Hyperliquid
(0.03% round trip): the maker rate alone, with no builder fee. That
understated the true cost up to ~9x**, in the journal, in backtests, and in
every R:R the risk layer approved.

### Why trading smaller does not fix fees, and what does

Fees are a percentage of the position, so they scale with size exactly as
profit does. A $10 trade and a $10,000 trade lose the same *share* of their
profit to fees. What decides that share is **how far price has to move to
the target**, compared with the 0.26% round trip:

| Trade style | Stop | Target | Gross R:R | Net R:R | Fees take | Break-even win rate |
|---|---|---|---|---|---|---|
| 1m scalp | 0.30% | 0.50% | 1.7 | 0.43 | 52% of the target | 70% |
| 1m at Maya's minimum gates (20x) | 0.15% | 0.60% | 4.0 | 0.83 | 43% | 55% |
| 5m swing | 0.50% | 2.0% | 4.0 | 2.29 | 13% | 30% |
| 15m swing | 0.80% | 3.2% | 4.0 | 2.77 | 8% | 26% |
| 1h swing | 1.5% | 6.0% | 4.0 | 3.26 | 4% | 23% |
| Demo BTC short | 0.56% | 4.64% | 8.3 | 5.35 | 6% | 16% |

The demo trade at minimum size ($10.69) wins $0.496 gross, pays $0.028 in
fees and nets **$0.468**. A stop-out costs $0.088. Fees are not what makes
that trade small; its size is. 1m scalping is where fees do the damage:
the target is barely larger than the round trip.

### The fee gate (risk layer, both venues)

Every candidate is screened net of fees:

- **ROI on margin** is computed on the move left *after* fees.
- **Fees may take at most `MAYA_MAX_FEE_SHARE` (20%)** of the move to TP1.
- **Net R:R ≥ `MAYA_MIN_NET_RR` (2.5)**, where net R:R =
  (target − fees) / (stop + fees). That is a break-even win rate under ~29%.

The gross `MIN_RR_FOR_ENTRY` (4.0) still applies on top. Expect the gate to
refuse most 1m setups through MetaMask. That is the correct answer for
those trades, not a bug. Move `MAYA_TIMEFRAME` to 15m or 1h, where targets
are many times the round trip.

### Fee calibration

On the Hyperliquid venue the preflight quotes a minimum-size order twice
(limit and market) and reads `feeRate` (your actual maker/taker rate at your
volume tier) and `builderFeeBips` (MetaMask's real builder fee). These
replace the defaults for the run, logged as `Fee model: ... (from mm perps
quote)`. A quote that omits `builderFeeBips` leaves the 10bps cap assumed.
Explicit `MAYA_FEE_MAKER_BPS` / `MAYA_FEE_TAKER_BPS` / `MAYA_BUILDER_FEE_BPS`
always win over the quote.

## The multi-coin scanner

`maya.scanner` reads many charts instead of waiting on one. Each candle close:

1. **Universe**: Hyperliquid's public market list (free, no key), filtered
   to coins with ≥ `MAYA_SCAN_MIN_VOLUME_USD` 24h volume that support your
   leverage, busiest `MAYA_SCAN_MAX_COINS` first. Live funding comes with it.
2. **Strategy**: each coin's last `MAYA_SCAN_LOOKBACK` closed candles
   (Binance public klines, which carry real taker-buy volume for CVD) run
   through the **same** signal processor and strategy engine the agent
   trades with.
3. **Chart desk**: Atlas (zones, structure), Echo (patterns at those zones)
   and Flow (CVD) confer. If the desk leans *against* a setup, it is vetoed
   (`MAYA_SCAN_DESK_VETO`). The desk only ever removes trades; Maya's own
   measurements found its verdict non-predictive on its own (see the README).
4. **Fee gate**: the risk screen above, per coin.
5. **Rank**: by net R:R after fees, then confluence. The LLM veto, if
   enabled, reviews only the trade actually chosen.

```bash
# Look only: which coins have a setup right now, and do they pay after fees?
MAYA_MODE=paper MAYA_VENUE=hyperliquid MAYA_TIMEFRAME=15m python -m maya.scanner

# Trade the best one (paper first; one position at a time, all hard limits apply)
MAYA_MODE=paper MAYA_VENUE=hyperliquid MAYA_TIMEFRAME=15m python -m maya.scan_run
```

Hyperliquid coins with no Binance USD-M contract are skipped (no real CVD
for them). `kPEPE`-style names map to Binance's `1000PEPEUSDT`. Set
`MAYA_SCAN_SYMBOLS=BTC,ETH,SOL` to pin a list.

### Measure it before trusting it: the sweep

```bash
MAYA_VENUE=hyperliquid python -m maya.backtest.sweep \
    --symbols BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,DOGEUSDT --timeframes 5m,15m,1h \
    --start 2025-01-01 --end 2025-12-31
```

This runs the real backtester, fee gate included, for every coin ×
timeframe pair. Each pair gets a row with gross profit, **fees paid**, net
profit, the share of gross profit fees took, drawdown, and a verdict such
as "fees ate it: profitable before fees, losing after". Scanning many pairs
also means some will look good by luck. Trust a pair only if it holds up
across several neighbours *and* on a later date range it was not chosen on.

## Session state across restarts

`trades_today`, `consecutive_losses`, and the day's realized PnL used to
reset to zero on every process restart — a real gap, since those back the
hard daily-trade-count and cooldown limits. They're now restored from the
trade journal (SQLite) on startup via `RiskManager.from_journal`, and the
restoration is **additively conservative**: e.g. if the journal shows a
losing streak already at the cooldown threshold, the process starts *in*
cooldown rather than assuming a clean slate. What's still not done: equity
itself isn't reconciled trade-by-trade against exchange history — for
testnet/live it's re-seeded from the current exchange USDT balance at
startup (see `_startup_reconciliation` in `maya/run.py`), which is accurate
but doesn't independently cross-check the journal's PnL math against it.

## Watching from your phone (iOS and Android)

The agent can serve a small, token-protected monitoring API
(`maya/api/server.py`) that two native phone apps — and a browser dashboard at
`/` — read. They show equity and state, the open position with its stop and
target, this run's net PnL and fees, recent trades and, for the scanner agent,
the last scan. The only thing they can change is **Halt**, which stops new
trades; there is no resume and no way to open a trade from a phone, by design.
Halting does not close an open position.

```bash
# on the machine running the agent
MAYA_API_ENABLED=true MAYA_API_HOST=0.0.0.0 \
MAYA_API_TOKEN=$(python -c "import secrets; print(secrets.token_urlsafe(24))") \
python -m maya            # or python -m maya.scan_run
```

Then in the app enter that machine's LAN IP (e.g. `192.168.1.24`), port
`8787` and the token. Both apps check the token when you press Connect.

| App | Where | Build |
|---|---|---|
| iOS 17+ (SwiftUI) | `ios/MayaMonitor.swiftpm` | Open in Xcode 15+ or Swift Playgrounds 4.4+ — see `ios/README.md` |
| Android 7+ | `android/` | `gradle :app:assembleDebug`, sideload the APK — see `android/README.md` |

| Env var | Default | Meaning |
|---|---|---|
| `MAYA_API_ENABLED` | `false` | Serve the API at all |
| `MAYA_API_HOST` | `127.0.0.1` | `0.0.0.0` to reach it from a phone on the same network |
| `MAYA_API_PORT` | `8787` | |
| `MAYA_API_TOKEN` | *(blank)* | Required; the server refuses to start without one |

The traffic is plain HTTP on your LAN: anyone on that network who has the
token can read the account and halt it. Use a network you trust.

**What is verified:** `tests/test_app_contract.py` reads the field lists from
both apps' sources and checks them against snapshots from a real scripted
trade and a real scanner run, so a renamed API field fails CI. The Android
code is type-checked against Android API stubs. **Not verified here:** neither
app has been compiled with its real SDK or run on a device in this repository's
CI (there is no Xcode or Android SDK in it) — build it once yourself before
relying on it.

## Telegram alerts and commands

`maya/api/telegram.py` is the Telegram side of Layer 7. It watches the
running agent and messages you in plain words when a trade opens (long or
short, which coin, why, and what the stop can lose and the target can gain,
with a chart in single-coin mode), when the stop moves to breakeven, when a
trade closes with its PnL and the new balance, and when the system pauses,
halts or resumes, with the reason and when it lifts. It also messages you
when Maya starts and stops, and after 00:00 UTC with the previous day's
trades and PnL.

The commands are also tap buttons under the chat box and a menu when you
type `/`. Typing the plain word (`status`, `today`, ...) works too.

| Command | Does |
|---|---|
| `/status` | balance, PnL, state, open trade with its risk and target in dollars |
| `/today` | today's (UTC) closed trades, wins, losses, PnL and fees |
| `/trades` | last 5 closed trades |
| `/scan` | scanner only: each coin's latest reading and why it was or was not traded |
| `/limits` | each hard limit and how close Maya is to it; when a pause ends |
| `/stats` | win rate, PnL, fees, profit factor for this run and all time |
| `/chart [tf]` | chart image with Maya's drawings, e.g. `/chart 15m` (single-coin agent) |
| `/explain` | what long, short, stop, target, R:R, breakeven, halt and the setups mean |
| `/halt confirm` | stop opening new trades. An open position is **not** closed. |

There is no resume command and no open-trade command, the same rule as the
dashboard. `/halt` without `confirm` only explains what it would do, and halt
is deliberately not a button, so a stray tap cannot stop trading.

Set it up once:

1. In Telegram, message **@BotFather**, send `/newbot`, and put the token in
   `.env` as `MAYA_TELEGRAM_BOT_TOKEN`.
2. Send your new bot any message.
3. `python -m maya.check_telegram` prints the bot's name and your chat id.
   Put the id in `MAYA_TELEGRAM_CHAT_IDS`.
4. `python -m maya.check_telegram --send` sends a test message.
5. Set `MAYA_TELEGRAM_ENABLED=true` and start `python -m maya` (or
   `python -m maya.scan_run`).

| Env var | Default | Meaning |
|---|---|---|
| `MAYA_TELEGRAM_ENABLED` | `false` | Run the bot at all |
| `MAYA_TELEGRAM_BOT_TOKEN` | *(blank)* | From @BotFather. A secret: it is never logged |
| `MAYA_TELEGRAM_CHAT_IDS` | *(blank)* | Comma-separated chats it answers; it refuses to start without one |
| `MAYA_TELEGRAM_POLL_S` | `5` | Seconds between checks for changes |
| `MAYA_TELEGRAM_CHART_ON_OPEN` | `true` | Attach a chart to "position opened" alerts |
| `MAYA_TELEGRAM_DAILY_SUMMARY` | `true` | After 00:00 UTC, send the previous day's trades and PnL |

Safety: the bot runs on its own threads and only reads the same snapshot the
dashboard reads, so a slow or unreachable Telegram delays alerts but never the
candle loop. Messages from chats not on the list get no reply. Messages sent
while Maya was not running are discarded at start, so yesterday's
`/halt confirm` can't halt today's run. A failure to start is logged and
trading continues. The scanner agent has no single chart, so `/chart` there
replies with an explanation.

**Not verified here:** the tests use a fake Telegram transport whose replies
follow the Bot API documentation. No real bot has been run from this
repository. `python -m maya.check_telegram --send` is the first real check.

## Position monitoring (testnet/live)

The candle-driven graph only advances once per closed 1-minute candle, but
on testnet/live the actual SL/TP orders live on the exchange and can fill at
any moment. `maya/execution/monitor.py` runs a background thread (testnet/
live only) that polls the exchange every 5s, and the moment it sees the
position has gone flat there, closes it locally with the *real* fill price/
fee pulled from `fetch_my_trades` — rather than waiting up to a minute for
the next candle, or (the old bug) having the candle-driven code try to send
a second close order after the exchange already filled it. Breakeven stop
moves now also sync to the exchange (`CCXTBroker.update_stop` cancels and
replaces the live stop order) instead of only updating the local dataclass.

## Candle scheduler

The ccxt feed used to tight-poll every ~6s regardless of the actual candle
close time. `maya/data/scheduler.py` now sleeps until just after each real
timeframe boundary and backs off exponentially on fetch errors — far fewer
API calls, and candles are fetched right after they actually close instead
of being caught mid-formation.

## Real-time WebSocket feed (opt-in)

REST polling (`CCXTFeed`, the default) only sees a candle once it's already
closed, and pieces its trades together with a follow-up REST call. That's
adequate for 1m scalping but isn't the continuous tick stream the spec's CVD/
absorption indicators (§4.2) are actually designed around. `maya/data/
websocket_feed.py` subscribes directly to Binance's combined-stream endpoint
(`<symbol>@kline_<tf>` + `<symbol>@aggTrade`), buffers real trade ticks per
candle window, and emits the candle the instant Binance marks it closed.

It's **off by default** — set `MAYA_USE_WEBSOCKET=true` to opt in for paper/
testnet/live. It's kept alongside `CCXTFeed` rather than replacing it: REST
is simpler with fewer failure modes, and is what's actually been run against
testnet. Prefer REST until the WebSocket path has real testnet hours on it.
The message-parsing/candle-assembly logic (`parse_kline_event`,
`parse_agg_trade_event`, `_handle_message`) is unit-tested against crafted
Binance-format payloads — see `tests/test_websocket_feed.py` — but the live
connection itself hasn't been exercised against a real Binance endpoint from
this environment (no network path to Binance here); test it against testnet
yourself before trusting it.

## Backtesting

`maya/backtest/runner.py` runs historical candles through the **unmodified**
live pipeline (same `maya/graph.py` / `maya/nodes.py`, no separate backtest
strategy code to drift out of sync) and reports the spec §14.1 go/no-go gate
(profit factor > 1.5, max drawdown < 20%, Sharpe > 1.0 annualized, ≥200
trades):

```bash
MAYA_SYMBOL=BTCUSDT MAYA_TIMEFRAME=1m \
MAYA_BACKTEST_START=2025-01-01 MAYA_BACKTEST_END=2025-12-31 \
python -m maya.backtest.runner
```

Historical klines come from Binance's public REST endpoint (no keys needed)
and are cached to CSV under `data/`, so repeat runs over the same range
don't re-download. Each kline carries Binance's **taker-buy volume** (field
9), which gives every candle its exact aggressive buy/sell split, so CVD,
absorption and AMT phase in a backtest run on **real order flow**, not a
reconstruction. Only caches written before that column existed fall back to
synthetic ticks, and the loader logs when it does.

Besides the gate, the report prints account-level numbers:

- **Return on account:** the change in equity over the run, in percent.
- **CAGR:** the annualised return. It is left blank for runs shorter than 90
  days, because annualising a few weeks turns noise into a headline.
- **Sortino:** like Sharpe, but it counts only losing days as risk.
- **Calmar:** CAGR divided by max drawdown.

Drawdown is still measured on the realised equity curve, so it is understated
while trades are open (see `maya/backtest/metrics.py`).

### Get the data once, then work offline

```bash
# From Binance's public API, straight into the cache the backtester reads:
python -m maya.data.download --symbols BTCUSDT,ETHUSDT,SOLUSDT \
    --timeframes 15m,1h --start 2025-01-01 --end 2025-12-31

# Where the API is blocked: monthly dump files from https://data.binance.vision
# (USD-M futures: data/futures/um/monthly/klines/<SYMBOL>/<TF>/), downloaded by browser:
python -m maya.data.download --import-dumps ~/Downloads/BTCUSDT-1h-2025-*.zip \
    --symbols BTCUSDT --timeframes 1h --start 2025-01-01 --end 2025-12-31
```

Both paths keep the taker-buy column, and the file names match what
`maya.backtest.runner` and `maya.backtest.sweep` look for. Funding history
is fetched alongside (`--no-funding` skips it).

### Charts

```bash
pip install matplotlib
MAYA_BACKTEST_PLOT=btc_1h.png python -m maya.backtest.runner      # one run
python -m maya.backtest.sweep ... --plot-dir charts/              # one PNG per pair
```

Each chart shows equity after fees, its running peak and the drawdown,
headed by trades, return, profit factor, fees paid, max drawdown, Sharpe
and the §14.1 GO/NO-GO verdict.

Drawdown and Sharpe are computed off the *realized* daily equity curve
(equity updates only when a trade closes), not a full intratrade
mark-to-market curve, so worst-case intratrade drawdown is understated
relative to a true tick-by-tick equity series.

## Research harness (`maya/research/`)

Any new trading idea is tested here before it touches the strategy. A
hypothesis is one fixed configuration that turns candles into hypothetical
trades. The harness charges costs on every trade and applies a pass rule that
was written before any result existed.

```bash
python -m maya.research list                      # declared hypotheses
python -m maya.research run cvd_follow_baseline   # test on the research window
python -m maya.research registry                  # every test so far, and the next threshold
python -m maya.research failures                  # one lesson per failed test
python -m maya.research holdout <id>              # once, and only after a research pass
```

Defaults are BTC/ETH/SOL on 15m bars from 2024-08-10 to 2026-08-09, the same
range as the README study (`--symbols`, `--timeframe`, `--start`, `--end`
change it). Data comes from the kline cache under `data/`.

How a test is judged:

- The newest 120 days are the holdout. `ResearchData.research` leaves them
  out, and `run_holdout()` is the only function that reads them. It runs once
  per hypothesis id, even if it crashes, and refuses ids with no research pass.
- The rest is split into 8 equal sub-periods.
- A hypothesis passes only with at least 100 trades, a mean net return above
  zero, a positive mean in at least 6 of 8 sub-periods, and a t-stat at or
  above the corrected threshold.
- The threshold starts at 2.0 and rises with a two-sided Bonferroni correction
  (alpha 0.05) on the number of research tests in the registry. The tenth test
  needs 2.81.
- Every test writes a row to the `hypotheses` table in `maya_journal.db`:
  `id, description, tested_at, t_stat, passed_gate, reason`. A test that
  raises still writes its row. There is no delete.

Failed tests are remembered. Each one stores a one-line lesson built from the
first reason it failed, such as `cvd_flip blocked in research: mean net -3.10
bps is not above zero after costs`. `python -m maya.research failures` lists
them, and `run` prints them before testing anything new. `run` also refuses an
id that already has a research row, because the same test on the same data
gives the same answer and only raises the threshold for later ideas; `--rerun`
overrides that when the data or code has changed. No memory library is used
for this (no mem0, no dspy); the registry is enough until something passes
the holdout.

The threshold counts the tests in *this* registry. On a machine that doesn't
hold the full history (a cloud session, a new PC), pass `--prior-tests N`
with the number of tests run elsewhere, e.g. `python -m maya.research run
trend_voltarget_pit --prior-tests 17`. It sets a floor on the count, so it
can only raise the bar, never lower it.

Hypotheses can size their trades (`Sample.weight`, for example
`trend_voltarget_pit` scaling each trade to a volatility target). The weight
applies to the net return and the buy-and-hold hurdle, so fees, slippage and
funding grow with position size. Unweighted hypotheses are unchanged.

Cost presets (`maya/research/costs.py`):

| Preset | Per side | Round trip | Fills |
|---|---|---|---|
| `taker` (default) | 4 bps fee + 1 bp slippage | 10 bps | all |
| `maker` | 2 bps fee, no slippage | 4 bps | 60%, seeded |
| `maker_filled` | 2 bps fee, no slippage | 4 bps | all (the generator simulated the fills) |

The maker fee and fill rate are assumptions, not venue measurements. The
holdout pass rule (30 trades, mean net above zero, t of 2.0) is also a choice
made when the harness was written.

Declared hypotheses that run the real graph (`pipeline_samples`) instead of a
bar-level rule:

| id | Bars | What it tests |
|---|---|---|
| `baseline_1m_setups` | 1m | the setups as shipped |
| `mtf_bias_filter` | 1m | the same setups, taken only with the 15m bias |
| `cvd_flip` | 15m | sweep and compression setups with the CVD confirmation reversed, nothing else on |
| `trail_1r_after_2r` | 1m | the same setups with a stop trailing 1R behind once 2R in profit |

`cvd_flip` exists because the README study found positive delta ahead of
negative returns. `MAYA_CVD_FLIP_SETUPS_ENABLED=true` adds the two flipped
setups (`liquidity_sweep_choch_cvd_flip`, `compression_breakout_cvd_flip`) to
a normal run; the originals are unchanged. `MAYA_SETUPS_ONLY=name,name` runs
only the named setups.

To add a hypothesis, write a generator and `register()` it in
`maya/research/hypotheses.py` under a new id. Changing an existing entry after
seeing its result is tuning.

## Is a return target realistic? (Monte Carlo simulator)

`maya/backtest/monte_carlo.py` simulates hundreds of thousands of **days** using
the risk parameters the live system actually uses, so a target return can be
checked against numbers instead of debated:

```bash
python -m maya.backtest.monte_carlo                          # just the distribution
python -m maya.backtest.monte_carlo --win-rate 0.49 --trades-per-day 5 --target 5
python -m maya.backtest.monte_carlo --compound --days 252     # annual path instead
python -m maya.backtest.monte_carlo --json                    # machine-readable
```

### A $10 account under the current limits

Re-run on 2026-11-16 with the current `RiskLimits` (10x, 10 trades a day, 10%
daily halt, 8% weekly halt, 10x notional cap):

```bash
python -m maya.backtest.monte_carlo --start-equity 10 --risk-model fixed_pct \
  --leverage 10 --stop-dist 0.5 --trades-per-day 5 --win-rate 0.25
```

$10 equity, 3% risk, 0.5% stop, so a $60 position risking $0.30. Costs are
the simulator's default (0.113% of notional a round trip, which is 22.7% of
every risk unit). 1,260,000 simulated days per row:

| Win rate assumed | Mean day | Median day | Worst day | Weeks halted by the 8% weekly limit | Days halted by the 10% daily limit |
|---|---|---|---|---|---|
| 20% | -0.87% | -3.68% | -7.23% | 68.9% | 0% |
| 25% | +0.10% | -3.68% | -7.23% | 57.6% | 0% |
| 30% | +1.44% | -0.53% | -7.23% | 46.6% | 0% |
| 45% | +8.34% | 0.00% | -7.23% | 21.0% | 0% |

How to read it:

- The win rates are inputs, not findings. The only measured figure for this
  strategy is the README's: no predictive signal. Break-even here is a 24.5%
  win rate, and nothing measured says Maya reaches it.
- A loss costs 3.68% of equity once fees are in. Two in a row is 7.2% and
  starts the cooldown, so no day loses more than that. **The 10% daily limit
  never fires.**
- A third loss in the same week crosses 8%, and the weekly limit halts
  trading until the next week. At a 25% win rate that happens in more than
  half of all weeks. As the limits stand, the weekly limit is the one that
  governs a $10 account, and it allows about three losing trades a week.
- Through MetaMask the round trip is up to 0.26%, more than twice the cost
  used here, so real results would be worse than every row.

The reported unit is a **day**, matching the cadence the system runs at: a 1m
strategy with a trades-per-day cap and a daily-loss halt. Internally it
still advances a week at a time, because the 8% weekly kill switch can only
bind across days — so a simulated day sits inside a week with its own history
rather than being an isolated coin flip. Equity resets weekly (not daily) for
the same reason; resetting every day would delete that limit from the model.

`--target` is **optional**. Omit it and the report just tells you what the risk
architecture can produce; pass a daily % only to test a goal you already have.

It prints a full report — assumptions, an ASCII distribution histogram,
percentiles, how often each risk limit actually fired, and (with `--target`) a
verdict. `--ascii` forces plain output on terminals that can't render box
characters; env vars (`MC_WIN_RATE`, `MC_TRADES_PER_DAY`, `MC_STOP_DIST_PCT`,
`MC_TARGET_PCT`, `MC_SIMULATIONS`) still work as flag defaults.

> Reading the median: on a selective strategy most days have no qualifying
> setup, so a median of `+0.00%` is a **flat day**, not a breakeven trade. The
> report's "Flat days (no trade)" row separates the two.

### Position sizing, leverage and the ROI gate

The system sizes positions one of two ways, set by `MAYA_SIZING_MODE`:

| Mode | Meaning | Size is | Leverage affects |
|---|---|---|---|
| `margin` (default) | commit `MAYA_MARGIN_PER_TRADE_USD` of collateral at `MAYA_LEVERAGE` | `margin x leverage` | **position size** |
| `risk` | size so a stop-out loses `MAYA_RISK_PER_TRADE_USD` | `risk / stop distance` | margin locked only |
| `risk_pct` | size so a stop-out loses `MAYA_RISK_PER_TRADE_PCT` of equity | `equity x pct / stop distance` | margin locked only |

Defaults are **$20 margin at 10x = $200 notional**. On a 0.7% stop that risks
**$1.40** per trade, 0.14% of a $1,000 account.

> **Leverage is not risk.** In `risk` mode, position size comes from the stop
> distance, so 5x and 10x produce *identical* P&L — leverage only changes how
> much collateral is tied up and where liquidation sits. It changes your
> exposure only in `margin` mode, where it sets the position size directly.
> `tests/test_monte_carlo.py` pins this.

Margin-mode sizing is additionally clamped by `MAX_RISK_PER_TRADE_USD`, so an
unusually wide stop cannot turn a "$20 trade" into a much larger loss.

**Liquidation.** At 10x with 0.5% maintenance margin, liquidation is a **9.50%**
adverse move while the stop sits at 0.70% — the stop consumes 7% of the
buffer. `MAX_LEVERAGE` is 10; `Settings` *rejects* anything higher rather than
silently clamping it, because a config typo that doubles position size is
exactly what the hard limits exist to catch.

**`min_roi_pct` is measured on margin.** It previously compared against the raw
*price move*, so a 40% threshold demanded a 40% move in BTC — which never
happens intraday, and meant **the risk node rejected every single trade in
every mode**. It now screens `TradeIntent.roi_on_margin_pct(leverage)`: the
scenario's 4.64% move at 10x is a 46.4% return on collateral and passes. Note
this makes the gate leverage-dependent by design — the same setup that clears
40% at 10x does not at 5x.

**Cost drag is the number to watch.** Fees plus 2bps of slippage per side come
to 0.141% of notional, which against a 0.7% stop is **20.1% of every dollar you
risk**, pushing the breakeven win rate from 20% to **24.0%**. This scales
inversely with stop distance, which is why very tight stops lose to costs
regardless of win rate.

**It now models what it claimed to model.** Two corrections changed its
conclusions substantially:

1. **Sizing.** It used to simulate `RiskLimits.MAX_RISK_PER_TRADE_PCT` (0.5%
   of equity) — a constant marked "legacy" that *nothing in the live system
   reads*. The risk manager passes `Settings.risk_per_trade_usd` ($20) to
   `calculate_position_notional`, which on the $1,000 default equity is **2%
   per trade, four times more**. Fixed-USD risk also means risk-as-%-of-equity
   *rises as you lose*, which fixed-percent modeling cannot express.
2. **The risk limits are simulated.** The 3% daily halt, the 2-consecutive-loss
   cooldown, the 8% weekly kill switch, the notional cap and the equity floor
   are all enforced per simulated day. They used to be listed as known
   omissions — tolerable at 0.5% risk, where six losses fit inside the daily
   limit, but not at 2%, where **two losing trades already exceed it**. The
   cooldown alone now ends ~32% of trading days, because
   `RiskManager.on_trade_closed` resets `consecutive_losses` *only on a win* —
   so a run sitting at 2+ losses re-arms the cooldown on every further loss.

At the **current defaults** ($20 margin at 10x, notional $200, risking $1.40 a
trade) the **mean day is +0.20%** at the assumed 45% win rate — you are
risking 0.14% of the account per trade, so the account cannot move fast.
Switch to `--risk-model fixed_usd --risk-usd 20` (risking $20 instead of
committing $20) and the same assumptions give a **+2.69% mean day**, because
position size is ~14x larger. The difference is sizing, not leverage — both
runs are 10x. (Re-run 2026-11-16 under the current limits. The 45% win rate
is an input; it has not been measured.)

The **median day is +0.00% in both**, and that is not a contradiction: the
system takes ~1.3 trades a day and ~20% of days have no qualifying setup at
all, so the middle of the distribution is a flat day. The mean is carried by
the ~37% of days that lose and the tail that wins — at fixed-USD sizing the
95th-percentile day is **+15.2%** against a mean of +2.57%. Judge this system
on the mean and the tail, not the median.

> **This is not a claim that 40%/week is achievable.** The simulator models
> the *risk architecture*, and assumes whatever win rate you hand it. At 1:4
> R:R the breakeven win rate is 22.9%, so the default 45% assumption encodes
> an enormous edge — that assumption, not the arithmetic, is the thing to be
> skeptical of. Validate the win rate against the backtest and paper-trading
> gates (§14.1/§14.2) before treating any of these figures as a forecast.

By default each simulated week restarts from `--start-equity`, so results
don't depend on `--days`. Pass `--compound` for the different question — what
a year of compounding looks like — where later weeks carry much larger equity
and therefore much smaller percentage swings.

## Optional LLM veto layer

```bash
export MAYA_LLM_ENABLED=true
export ANTHROPIC_API_KEY=sk-ant-...
```

When enabled, an LLM reviews each trade the rules already approved and may
**veto** it (it can never originate a trade — spec section 6.4).

- **Client:** the call goes through LangChain (`langchain_anthropic.ChatAnthropic`,
  built in `maya.strategy.llm_filter.build_chat_model`), the same stack the
  LangGraph pipeline runs on. It makes one attempt per review (`max_retries=0`),
  since a failed review approves anyway and retries would stall the candle.

- **Model:** `MAYA_LLM_MODEL`, default `claude-opus-5-5`, at
  `MAYA_LLM_EFFORT=low`. A veto is a short yes/no judgement. On this model
  thinking is always on and counts against the response budget, so the
  request allows 4,096 tokens.
- **Verdict format:** `{"approve": bool, "reason": str}`, enforced by a JSON
  schema (structured outputs). A reply can no longer be prose or fenced JSON
  that fails to parse.
- **Refusals:** on models that support it, the request opts into server-side
  `fallbacks: "default"`. If a safety classifier declines the review, the API
  re-runs it on Anthropic's recommended substitute within the same call.
- **Failure is never a block:** a refusal, a truncated reply, unparseable
  output or a network error all **approve** the trade, with a warning. The
  deterministic risk layer (hard limits, liquidation guard, fee gate) is the
  gate, and an API outage must not stop trading or strand a decision.
- **Scanner:** the per-coin replays never call the LLM. Only the one trade
  actually chosen is reviewed, with that coin's real signal.
- **Context:** with `MAYA_PULSE_ENABLED=true` the review also receives
  MetaMask Pulse's market summary (see the MetaMask section).
- **What it cost:** when the veto is on, the end-of-run summary prints its
  API calls, input and output tokens (thinking included, as billed), and how
  many trades it approved, vetoed or approved by failing open. Prices are not
  hard-coded because they change; multiply by the current rates for the
  model. Whether a vetoed trade would have won is not measured yet.

## Optional LangSmith tracing

Maya runs on LangGraph and calls Claude through LangChain, so LangSmith can
record the LLM veto and, if you want, every graph run.

```bash
# in .env
MAYA_LANGSMITH_TRACE=llm          # off | llm | graph
LANGSMITH_API_KEY=lsv2_...        # LangSmith: Settings -> API Keys
MAYA_LANGSMITH_PROJECT=maya
```

- **`llm`**: one trace per LLM veto, tagged `llm_veto` with symbol, setup and
  direction in the metadata. Vetoes only run on trades the rules approved, so
  this is a few traces a day. Needs `MAYA_LLM_ENABLED=true` to have anything
  to trace.
- **`graph`**: also one trace per closed candle (`maya_candle`), showing every
  node. On 1m that is about 1,440 traces a day, which uses up a free plan's
  monthly allowance within days. Use it for short debugging runs.
- **Switch:** tracing is scoped per call with `langsmith.tracing_context`. A
  global `LANGSMITH_TRACING=true` does not turn it on, and `off` overrides it.
- **Safety:** tracing never blocks trading. Upload errors are logged by the
  LangSmith client in the background and the candle loop carries on.
- **EU accounts:** set `LANGSMITH_ENDPOINT=https://eu.api.smith.langchain.com`.
- Tests pin `MAYA_LANGSMITH_TRACE=off` (`tests/conftest.py`), so a key in your
  `.env` never sends test runs.
- **Scanner agent:** `python -m maya.scan_run` does not run the LangGraph
  pipeline. It calls the scanner directly, so it has its own spans. In `graph`
  scope each step is one `maya_scan_step` trace containing `scan` (every coin
  with its setup, net R:R, fee share and rejection reason), `review_best` and,
  while a trade is open, `manage_position`.

### LangSmith shows no agent runs?

Check these in order:

1. **Is the tracing code installed?** `python -c "import maya.tracing"` must
   succeed. If it fails, the branch you run doesn't have it yet.
2. **Is the scope `graph`?** `off` sends nothing. `llm` traces only LLM veto
   calls, which need `MAYA_LLM_ENABLED=true` *and* a trade that has already
   passed every rule — with this strategy that can be zero for days. To see
   the agent itself, use `MAYA_LANGSMITH_TRACE=graph`.
3. **Did startup confirm it?** The log must show
   `LangSmith tracing ON: scope=graph project=…`. A warning that
   `LANGSMITH_API_KEY is empty` means the key isn't loaded (wrong `.env`, or
   the container wasn't given it).
4. **Right project?** Traces go to `MAYA_LANGSMITH_PROJECT` (default `maya`),
   not LangSmith's `default` project.
5. **Can the machine reach LangSmith?** Lines like
   `Failed to multipart ingest runs … api.smith.langchain.com` mean the runs
   were created but the network refused the upload (firewall, proxy, or the
   wrong region — EU keys need the EU endpoint).

## Tests

```bash
python -m pytest -q
```

Covers the order-flow indicators, the risk limits/kill-switch, and an
end-to-end integration run through the LangGraph pipeline.

`requirements.txt` does not install `pytest` or `ruff`; add them with
`python -m pip install pytest ruff`. GitHub Actions
(`.github/workflows/tests.yml`) runs lint and the suite on Linux and Windows,
with Python 3.11 and 3.13, for every pull request and every push to `main`.

## How the graph is wired

`maya/graph.py` builds a `StateGraph` invoked once per candle:

```
START → manage (L5) → signal (L2) → strategy (L3) → learning (L6) → risk (L4) → execution (L5) → END
```

- **manage** advances any open position against the new candle (SL/TP,
  breakeven, max-duration) and writes closed trades to the journal (L6).
- **signal** computes CVD, volume profile, absorption, divergence, AMT phase.
- **strategy** runs the three setups, scores confluence, applies the LLM veto.
- **risk** runs the kill switch and screens the intent against the hard limits.
- **execution** opens approved trades via the paper or ccxt broker.

The ingestion loop (L1) lives in `maya/run.py`; monitoring (L7) is the
structured logging plus the journal metrics.

## What's implemented vs. stubbed

**Implemented & runnable:** all seven layers wired through LangGraph, the three
setups, confluence scoring, the full hard-limit risk gate + kill switch,
position sizing, paper execution with SL/TP, profit lock, trailing stop and
duration management, the
SQLite trade journal + metrics, the optional LLM veto, and a ccxt broker/feed
for paper/testnet/live. A standalone `check_connection.py` diagnostic;
journal-backed restoration of `trades_today`/`consecutive_losses`/daily PnL
on restart; a boundary-aligned candle scheduler instead of tight polling; a
background position monitor that reconciles real exchange fills faster than
the candle cadence and syncs breakeven stop moves to the exchange; an opt-in
real-time WebSocket feed (`MAYA_USE_WEBSOCKET=true`); and an event-driven
backtester that runs the unmodified live pipeline over historical klines
and reports the spec §14.1 go/no-go gate.

**Added since, and where each stands:**

| Piece | Default | Tested how |
|---|---|---|
| Research harness, registry, holdout | n/a | unit tests; no hypothesis run on market data |
| Small-account risk limits | on | unit tests |
| Profit lock (breakeven plus fees) | on | unit tests on invented bars |
| Trailing stop, `pct` and `r` modes | off | unit tests on invented bars; hypothesis not run |
| Lessons table and veto (`learning` node) | on | unit tests; effect on results not measured |
| 15m bias filter | off | unit tests; hypothesis not run |
| 15s trigger | off | unit tests on invented ticks; cannot be backtested without tick history |
| Flipped-CVD setups | off | unit tests; hypothesis not run |
| Post-only entry simulation | off | unit tests; fill probability is an assumption |
| Kronos input | off | unit tests with a stand-in predictor; real model never loaded |
| Hyperliquid SDK broker | off | unit tests with a fake venue; never run against the venue |
| Chart drawings (trendlines, patterns, Fibonacci, breakouts) and `/api/chart` | drawn on request, never traded | unit tests on invented shapes; two live charts checked by eye; `chart_breakout_15m` not run |

**Intentionally minimal (extend before live use):** funding rate / OI /
long-short ratio and the news-blackout calendar are placeholders; order-book
depth and liquidation streams from spec §4.2 aren't subscribed to yet
(kline + aggTrade only). The L7 UI is the dashboard plus the Telegram bot
(see "Telegram alerts and commands"), which is unverified against a real bot. State
reconciliation (spec §8.4) covers the startup gate and the ongoing position
monitor, but doesn't do a full order-book-level audit, and equity is
re-seeded from the exchange balance rather than independently cross-checked
against the journal's cumulative PnL. The backtester's trade-tick data is
synthetically reconstructed from OHLCV shape, not real historical ticks
(see `maya/backtest/data_loader.py`) — treat backtest results as directional,
not a precise live forecast. The WebSocket feed's parsing/assembly logic is
unit-tested but hasn't had real testnet connection hours on it yet.

---

## The desk (`maya/agents/`)

Six pipeline agents and four analysts. The analysts do not run in sequence —
they all read the same bar and each files a `Finding` (verdict, confidence,
evidence), which Maya combines into a `Conference`.

```python
from maya.agents import desk
conference = desk.confer(candles, signal, risk_manager, now_ts)
print(conference.summary())
# bullish(+1.21) | Atlas:bullish(0.85) Echo:bullish(0.63) Flow:bearish(0.12)
```

Why a conference instead of a bigger confluence integer: when the system
declines a trade you can read *who* disagreed and why. A score going from 7 to
6 tells you nothing.

**Maya's three rules**

1. `Sentinel`'s `BLOCK` is absolute — no weight of opinion beats "the account
   cannot take another trade".
2. A split desk stands down. If the losing side holds more than `MAX_DISSENT`
   (40%) of total opinion, Maya declines rather than sizing small. Averaging a
   genuine conflict is how a system ends up trading its own confusion.
3. Weights (`Atlas` 1.0, `Echo` 0.7, `Flow` 0.6) are **declared, not fitted**.
   Fitting them to the same window that produced the measurements would be
   curve-fitting with extra steps.

### Atlas — support and resistance as *zones*

A level is a region price repeatedly cared about, not a line through one wick.
Atlas clusters confirmed swings (which need bars on both sides, so no lookahead)
into zones scored by touches (50%), volume (30%) and recency (20%). Zones pad to
a minimum width — touches landing on the identical print would otherwise give a
zero-width zone price can never be *inside*.

### Echo — patterns in context

The pattern library (`maya/signals/patterns.py`) is context-free by design: a
hammer is a shape. Echo supplies the meaning. Shape alone earns 0.25; a pattern
printing at a zone that agrees with it earns up to +0.45 more, scaled by zone
strength. Context is judged on the bar's **range**, not its close — a rejection
candle tests a level with its wick and closes away from it.

### Flow — and a deliberate inversion

`DELTA_IS_MOMENTUM = False`. Measured over 24 months, positive delta preceded
negative forward returns in 8/8 sub-periods on BTC and SOL. Flow encodes the
measured reading; the legacy setups in `maya/strategy/setups.py` are **not**
flipped, because silently inverting a live strategy on a sub-2bps effect would
be reckless. Change one, deliberately, when you decide to.

## Technicals & patterns (`maya/signals/`)

`oscillators.py` — SMA, EMA, ATR, RSI, MACD, Bollinger, VWAP, SuperTrend.
Wilder smoothing where the definition calls for it, so values match charting
packages. Every function returns `None` rather than a short-window value: a
14-period RSI seeded from 4 bars is a different indicator, not a weaker one.

`patterns.py` — doji, marubozu, hammer, shooting star, bullish/bearish
engulfing, morning star, evening star, inside bar. All thresholds are ratios,
so a $0.30 SOL candle and a $65,000 BTC candle read identically.

`technicals.py` — EMA trend with a dead band (without it, EMAs sitting on top
of each other flip the trend every bar), swing structure, S/R levels.

`timeframes.py` — folds the 1m stream into higher timeframes. Buckets are
epoch-aligned, and a bar is published only once a later bar proves it closed,
so backtest and live see the same bar at the same moment.
