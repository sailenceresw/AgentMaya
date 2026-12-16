"""Tests for the backtester — metrics math and the runner reusing the real
pipeline over synthetic/scripted candles (no network needed)."""
from maya.backtest.metrics import (
    BacktestMetrics,
    _max_drawdown_pct,
    _sharpe_annualized,
    compute_metrics,
    payoff_and_breakeven,
    recovery_gain_pct,
)
from maya.backtest.runner import run_backtest
from maya.config import RunMode, Settings
from maya.data.ingestion import SimulatedFeed
from maya.data.scenarios import ScenarioFeed
from maya.execution.engine import TradeResult
from maya.execution.models import Position
from maya.journal.store import TradeJournal


def _row(pnl: float, result: str):
    return {"pnl_usdt": pnl, "result": result}


def test_max_drawdown_from_flat_equity_is_zero():
    assert _max_drawdown_pct([1000, 1000, 1000]) == 0.0


def test_max_drawdown_picks_worst_peak_to_trough():
    # peak 1200 -> trough 900 is the worst drawdown, not 1000 -> 900
    series = [1000, 1200, 1100, 900, 950]
    assert abs(_max_drawdown_pct(series) - (300 / 1200 * 100)) < 1e-9


def test_sharpe_zero_for_constant_returns_with_no_variance():
    assert _sharpe_annualized([0.01, 0.01, 0.01]) == 0.0


def test_sharpe_positive_for_consistently_positive_returns():
    assert _sharpe_annualized([0.01, 0.02, 0.015, 0.008]) > 0


def test_compute_metrics_profit_factor_and_gate():
    rows = [_row(50, "win"), _row(-10, "loss"), _row(60, "win")]
    daily_equity = {0: 1000, 86_400_000: 1100}
    m = compute_metrics(daily_equity, rows, start_equity=1000)
    assert m.trades == 3
    assert abs(m.win_rate - (2 / 3 * 100)) < 0.01
    assert abs(m.profit_factor - (110 / 10)) < 1e-6
    gate = m.passes_gate()
    assert gate["trades >= 200"] is False  # only 3 trades here


def test_opening_loss_is_a_drawdown_from_the_starting_equity():
    """The first recorded close can already be below the equity we started
    with. That drop is a drawdown, and the recovery figure has to say so."""
    m = compute_metrics({86_400_000: 900.0}, [], start_equity=1000)
    assert m.max_drawdown_pct == 10.0
    assert m.recovery_gain_pct == round(0.1 / 0.9 * 100, 2)


def test_compute_metrics_handles_zero_trades():
    m = compute_metrics({0: 1000}, [], start_equity=1000)
    assert m.trades == 0
    assert m.win_rate == 0.0
    assert m.expectancy == 0.0
    assert m.payoff_ratio is None
    assert m.breakeven_win_rate is None
    assert m.recovery_gain_pct == 0.0


def test_payoff_breakeven_and_recovery_from_drawdown():
    """Avg win $40, avg loss $10 -> payoff 4, breakeven 20%.
    Peak 1000 to trough 800 is a 20% drawdown, which needs a 25% gain."""
    rows = [_row(50, "win"), _row(-10, "loss"), _row(30, "win")]
    day = 86_400_000
    m = compute_metrics({0: 1000.0, day: 800.0, 2 * day: 900.0}, rows, start_equity=1000)
    assert m.payoff_ratio == 4.0
    assert m.breakeven_win_rate == 20.0
    assert m.max_drawdown_pct == 20.0
    assert m.recovery_gain_pct == 25.0
    assert payoff_and_breakeven([40], [10]) == (4.0, 20.0)
    assert payoff_and_breakeven([10], []) == (None, None)
    assert recovery_gain_pct(50) == 100.0
    assert recovery_gain_pct(100) is None
    assert recovery_gain_pct(0) == 0.0


def test_journal_reports_the_same_three_numbers(tmp_path):
    journal = TradeJournal(db_path=str(tmp_path / "j.db"))

    def close(pnl, result, ts):
        pos = Position("BTCUSDT", "long", "liquidity_sweep_choch", 100, 99, 104,
                       1, 100, 5, ts - 60_000, 8, 4.0)
        journal.record(TradeResult(pos, 100, pnl, 0.1, 1.0, result, ts, "stop_loss"), [])

    close(40.0, "win", 1_000)
    close(-10.0, "loss", 2_000)
    m = journal.metrics(start_equity=1000)
    # Peak 1040, then 1030: drawdown 10/1040, recovery = that / (1 - that).
    assert m["payoff_ratio"] == 4.0
    assert m["breakeven_win_rate"] == 20.0
    assert m["recovery_gain_pct"] == round((10 / 1040) / (1 - 10 / 1040) * 100, 2)
    assert journal.metrics()["recovery_gain_pct"] is None  # no equity to measure against
    journal.close()


def test_backtest_runner_replays_scenario_and_matches_live_run():
    """The scenario feed produces one winning trade live (test_integration.py);
    the backtester must reproduce the exact same result since it reuses the
    same unmodified pipeline."""
    settings = Settings(mode=RunMode.SIM, scenario=True, start_equity=1000, max_candles=0)
    metrics = run_backtest(settings, ScenarioFeed(settings).candles())
    assert metrics.trades == 1
    assert metrics.win_rate == 100.0
    assert metrics.total_pnl_usdt > 0
    assert metrics.end_equity > metrics.start_equity


def test_backtest_runner_handles_a_run_with_no_trades():
    settings = Settings(mode=RunMode.SIM, start_equity=1000, max_candles=50)
    metrics = run_backtest(settings, SimulatedFeed(settings, seed=1).candles())
    assert metrics.trades >= 0
    assert metrics.start_equity == 1000


def test_gate_all_pass_when_criteria_met():
    m = BacktestMetrics(trades=250, win_rate=45, profit_factor=2.0,
                        total_pnl_usdt=500, start_equity=1000, end_equity=1500,
                        max_drawdown_pct=10.0, sharpe_annualized=1.5, expectancy=2.0)
    assert all(m.passes_gate().values())


def test_gate_fails_on_drawdown_even_if_profitable():
    m = BacktestMetrics(trades=250, win_rate=45, profit_factor=2.0,
                        total_pnl_usdt=500, start_equity=1000, end_equity=1500,
                        max_drawdown_pct=25.0, sharpe_annualized=1.5, expectancy=2.0)
    gate = m.passes_gate()
    assert gate["max_drawdown < 20%"] is False
    assert not all(gate.values())


# -- funding schedule ------------------------------------------------------- #
from maya.backtest.funding import FundingSchedule


def test_funding_schedule_uses_the_last_settled_rate():
    s = FundingSchedule([(1_000, 0.0001), (9_000, -0.0002)])
    assert s.rate_at(5_000) == 0.0001     # between settlements
    assert s.rate_at(9_000) == -0.0002    # exactly on one
    assert s.rate_at(50_000) == -0.0002   # after the last


def test_funding_schedule_never_reads_the_next_settlement():
    """The upcoming rate is not knowable at that moment; using it would leak
    the future into every signal that touches funding."""
    s = FundingSchedule([(10_000, 0.05)])
    assert s.rate_at(9_999) == 0.0


def test_empty_funding_schedule_is_flat_not_an_error():
    assert FundingSchedule([]).rate_at(123) == 0.0
    assert len(FundingSchedule(None)) == 0


def test_funding_schedule_sorts_unordered_input():
    s = FundingSchedule([(9_000, -0.0002), (1_000, 0.0001)])
    assert s.rate_at(5_000) == 0.0001


def test_open_position_at_end_of_backtest_is_marked_to_the_last_close():
    """Regression: the forced close used the entry price at ts=0, booking
    ~$0 PnL, planting a 1970 point in the equity curve and skipping the risk
    manager."""
    from maya.backtest.runner import run_backtest
    from maya.config import RunMode, Settings
    from maya.data.scenarios import ScenarioFeed

    settings = Settings(mode=RunMode.SIM, scenario=True)
    scenario = list(ScenarioFeed(settings).candles())
    # Find the entry bar, then stop one bar after it so the trade is still open.
    from maya.signals.processor import SignalProcessor
    from maya.strategy.engine import StrategyEngine
    proc, strat = SignalProcessor(settings.symbol, htf_timeframes=settings.htf_list), \
        StrategyEngine(settings)
    cut = next(i for i, c in enumerate(scenario) if strat.evaluate(proc.process(c)))
    candles = scenario[: cut + 2]

    path = ":memory:"
    metrics = run_backtest(settings, iter(candles), journal_path=path, progress_every=0)
    assert metrics.trades == 1
    entry = 66800.0
    last_close = candles[-1].close
    expected_gross_sign = 1 if last_close < entry else -1   # the scenario trade is a short
    assert (metrics.total_pnl_usdt + metrics.total_fees) * expected_gross_sign > 0
    assert metrics.end_equity == metrics.start_equity + metrics.total_pnl_usdt
