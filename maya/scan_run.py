"""Scanner-driven agent: watch many coins, hold at most one trade.

Each time a candle of ``MAYA_TIMEFRAME`` closes:

* **flat** — :class:`~maya.scanner.Scanner` reads every coin in the universe,
  and the best candidate that clears the strategy, the chart desk, the
  fee-aware risk gate and the LLM veto (if enabled) is opened;
* **in a position** — that coin's newly closed candles are fed to the
  execution engine, which applies the stop/target, the breakeven move and
  the max-duration close exactly as the single-symbol agent does.

Everything below the choice of coin is the existing machinery: the same
risk manager and hard limits (one position, daily caps, kill switch), the
same brokers (paper, Binance, MetaMask/Hyperliquid), the same journal, and
the same venue position monitor for real orders.

    MAYA_MODE=paper MAYA_TIMEFRAME=15m python -m maya.scan_run
"""
from __future__ import annotations

import sys
import time

from langsmith import traceable
from loguru import logger

from maya.config import RunMode, Settings, get_settings
from maya.data.models import Candle
from maya.execution.engine import ExecutionEngine
from maya.journal.store import TradeJournal
from maya.risk.manager import RiskManager, SystemState
from maya.scanner import Candidate, Scanner, format_table
from maya.timeframe import timeframe_ms


# -- LangSmith span shaping ---------------------------------------------------- #
# The scanner is plain Python, not a LangGraph graph, so `trace(settings, "graph")`
# alone records nothing for it: tracing_context only captures runnables and
# @traceable functions. These spans make each scan step visible, and the
# process_* hooks keep the payload to small summaries instead of candle arrays
# and dataclass reprs. With tracing off they are pass-throughs.
def _drop_self(inputs: dict) -> dict:
    return {k: v for k, v in inputs.items() if k != "self"}


def _summary(c: Candidate) -> dict:
    return {
        "coin": c.market.coin,
        "tradable": c.tradable,
        "rejected": c.rejected or None,
        "setup": c.intent.setup_name if c.intent else None,
        "direction": c.intent.direction if c.intent else None,
        "net_rr": round(c.net_rr, 3),
        "fee_share": round(c.fee_share, 3),
        "desk": c.desk_verdict,
    }


def _one(c: Candidate | None) -> dict:
    return {"candidate": _summary(c) if c is not None else None}


def _many(cs: list[Candidate]) -> dict:
    return {"coins": [_summary(c) for c in cs]}


def _review_inputs(inputs: dict) -> dict:
    return {"candidates": len(inputs.get("results") or [])}


class ScanAgent:
    """One scan-or-manage step per closed candle. Clock-free, so testable."""

    def __init__(self, settings: Settings, journal: TradeJournal, scanner: Scanner,
                 execution: ExecutionEngine, risk: RiskManager) -> None:
        self.settings = settings
        self.journal = journal
        self.scanner = scanner
        self.execution = execution
        self.risk = risk
        self._last_managed_ts = 0
        self.last_scan: list[Candidate] = []   # read by the monitoring API
        self.last_scan_ts = 0                  # when it ran (ms), for "last checked at"
        self.steps = 0
        self.got_data = False                  # did the last step read any candles?

    @traceable(name="maya_scan_step", run_type="chain",
               process_inputs=_drop_self, process_outputs=_one)
    def step(self, now_ts: int) -> Candidate | None:
        """Advance one candle. Returns the candidate opened, if any."""
        self.steps += 1
        self.got_data = False
        self.risk.check_kill_switch(now_ts)
        if self.execution.has_position:
            self._manage(now_ts)
            return None
        if self.risk.account.state is SystemState.HALTED:
            return None

        results = self._scan(now_ts)
        self.last_scan, self.last_scan_ts = results, now_ts
        self.got_data = any(not c.rejected.startswith("no candles") for c in results)
        logger.info("scan:\n{}", format_table(results))
        best = self._review(results)
        if best is None:
            logger.info("no coin offers a trade that pays after fees this candle")
            return None
        if self.execution.open(best.intent, best.decision, now_ts):
            self.risk.on_trade_opened()
            self._last_managed_ts = now_ts
            logger.info("OPENED {} {} via {} — net R:R {:.2f} after fees, desk {}",
                        best.market.coin, best.intent.direction, best.intent.setup_name,
                        best.net_rr, best.desk_verdict)
            return best
        return None

    @traceable(name="scan", run_type="chain",
               process_inputs=_drop_self, process_outputs=_many)
    def _scan(self, now_ts: int) -> list[Candidate]:
        return self.scanner.scan(now_ts)

    @traceable(name="review_best", run_type="chain",
               process_inputs=_review_inputs, process_outputs=_one)
    def _review(self, results: list[Candidate]) -> Candidate | None:
        return self.scanner.review_best(results)

    @traceable(name="manage_position", run_type="chain", process_inputs=_drop_self)
    def _manage(self, now_ts: int) -> None:
        pos = self.execution.position
        try:
            candles = self.scanner.fetch_candles(pos.symbol, 5)
        except Exception as exc:  # noqa: BLE001 - the venue still holds the stop
            logger.warning("could not fetch candles for open {}: {}", pos.symbol, exc)
            return
        self.got_data = bool(candles)
        for candle in candles:
            if candle.timestamp <= max(self._last_managed_ts, pos.opened_ts):
                continue
            self._last_managed_ts = candle.timestamp
            result = self.execution.manage(candle)
            if result is not None:
                self._record(result, candle)
                break

    def _record(self, result, candle: Candle) -> None:
        self.journal.record(result, result.position.confluences)
        self.risk.on_trade_closed(result.pnl_usdt, candle.timestamp)
        logger.info("Trade closed: {} {} {} pnl={:.2f} fees={:.2f} ({})",
                    result.position.symbol, result.position.setup_name, result.result,
                    result.pnl_usdt, result.fees_usdt, result.reason)


def should_stop(risk: RiskManager, execution: ExecutionEngine) -> bool:
    """Stop the loop only for a halt a person must clear, and only when flat.

    A daily or weekly loss halt lifts at the next period; the loop has to be
    running to see that period start.
    """
    return (risk.account.state is SystemState.HALTED and not execution.has_position
            and not risk.halt_lifts_by_itself)


def _sleep_to_next_close(tf_ms: int, grace_s: float = 3.0) -> None:
    """Sleep until just after the current candle closes."""
    now_ms = int(time.time() * 1000)
    next_close = (now_ms // tf_ms + 1) * tf_ms
    time.sleep(max((next_close - now_ms) / 1000 + grace_s, 0))


def main() -> None:
    from maya.run import (
        _configure_logging,
        _guard_live,
        _report_scan,
        _start_api,
        _start_telegram,
        _startup_reconciliation,
        _stop_telegram,
    )

    settings = get_settings()
    _configure_logging(settings)
    if settings.mode is RunMode.SIM:
        logger.critical("The scanner needs live market data — use MAYA_MODE=paper "
                        "(or testnet/live).")
        sys.exit(2)
    _guard_live(settings)
    from maya.tracing import log_startup, trace
    log_startup(settings)
    equity = _startup_reconciliation(settings)
    now_ts = int(time.time() * 1000)

    journal = TradeJournal()
    risk = RiskManager.from_journal(settings, equity, journal, now_ts)
    execution = ExecutionEngine(settings)
    agent = ScanAgent(settings, journal, Scanner(settings, risk=risk), execution, risk)

    monitor = None
    if settings.uses_real_orders:
        from maya.execution.monitor import PositionMonitor
        monitor = PositionMonitor(settings, execution, journal, risk)
        monitor.start()

    # The same dashboard/API as the single-symbol agent (off unless
    # MAYA_API_ENABLED), plus the latest scan in its snapshot.
    api = _start_api(settings, agent, journal, lambda: agent.steps)
    telegram = _start_telegram(settings, agent, journal, lambda: agent.steps)

    logger.info("=== Maya scanner === mode={} tf={} up to {} coins",
                settings.mode.value, settings.timeframe, settings.scan_max_coins)
    tf_ms = timeframe_ms(settings.timeframe)
    # The scanner polls on its own clock, so "data arrived" means a step that
    # actually read candles for at least one coin.
    from maya.data.watchdog import FeedWatchdog
    watchdog = FeedWatchdog(
        settings.timeframe,
        on_stale=lambda gap: risk.check_kill_switch(int(time.time() * 1000),
                                                    data_stale=True)).start()
    try:
        while True:
            # graph scope: one LangSmith trace per scan step, like run.py's
            # one trace per candle. A no-op unless MAYA_LANGSMITH_TRACE=graph.
            with trace(settings, "graph", tags=["scanner"],
                       metadata={"step": agent.steps + 1}):
                agent.step(int(time.time() * 1000))
            if agent.got_data:
                watchdog.beat()
            if should_stop(risk, execution):
                logger.critical("System HALTED ({}). Stopping.",
                                ", ".join(risk.account.halt_reasons))
                break
            _sleep_to_next_close(tf_ms)
    except KeyboardInterrupt:
        logger.info("Interrupted by user.")
    finally:
        watchdog.stop()
        if monitor is not None:
            monitor.stop()
        if api is not None:
            api.stop()
        # Same clean-shutdown rule as the single-symbol agent: flatten, so a
        # restart never finds a venue position the fresh process doesn't know.
        if execution.has_position:
            from maya.execution.engine import flatten_on_shutdown

            pos = execution.position
            price = pos.entry_price
            try:   # best effort: the coin's latest close, for honest PnL
                recent = agent.scanner.fetch_candles(pos.symbol, 1)
                if recent:
                    price = recent[-1].close
            except Exception as exc:  # noqa: BLE001
                logger.warning("no closing price for {} ({}); booking at entry", pos.symbol, exc)
            flatten_on_shutdown(execution, risk, journal, price, int(time.time() * 1000))
        _report_scan(risk, journal)
        _stop_telegram(telegram, settings, agent, journal, agent.steps)
        journal.close()


if __name__ == "__main__":
    main()
