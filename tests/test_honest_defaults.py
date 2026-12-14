"""Pins the defaults tightened while no strategy has passed the research gates."""
from __future__ import annotations

from math import comb

import pytest

from maya.config import RiskLimits, RunMode, Settings
from maya.run import _guard_min_live_equity


def _false_veto_chance(n: int, true_win_rate: float, min_win_rate: float) -> float:
    """Chance a setup that really wins ``true_win_rate`` of the time shows a
    win rate under ``min_win_rate`` across ``n`` matched trades."""
    return sum(comb(n, k) * true_win_rate ** k * (1 - true_win_rate) ** (n - k)
               for k in range(n + 1) if k / n < min_win_rate)


def test_default_risk_is_half_a_percent_at_moderate_leverage():
    s = Settings(mode=RunMode.SIM)
    assert s.risk_per_trade_pct == 0.5
    assert s.leverage == 5


def test_daily_loss_limit_is_tighter_than_weekly():
    assert RiskLimits.DAILY_LOSS_LIMIT_PCT < RiskLimits.WEEKLY_LOSS_LIMIT_PCT


def test_lessons_veto_needs_enough_trades_to_mean_something():
    s = Settings(mode=RunMode.SIM)
    assert s.lessons_min_matches == 20
    # A setup that wins 30% of the time, comfortably above a 1:4 trade's 20%
    # breakeven: five matches veto it about one time in six, twenty rarely.
    assert _false_veto_chance(5, 0.30, s.lessons_min_win_rate) > 0.15
    assert _false_veto_chance(20, 0.30, s.lessons_min_win_rate) < 0.25
    assert (_false_veto_chance(20, 0.30, s.lessons_min_win_rate)
            < _false_veto_chance(5, 0.30, s.lessons_min_win_rate))


def test_live_refuses_an_account_too_small_for_fees():
    live = Settings(mode=RunMode.LIVE, live_confirm="I_UNDERSTAND_THE_RISK")
    with pytest.raises(SystemExit):
        _guard_min_live_equity(live, 10.0)
    _guard_min_live_equity(live, RiskLimits.MIN_LIVE_EQUITY_USDT)


@pytest.mark.parametrize("mode", [RunMode.SIM, RunMode.PAPER])
def test_small_accounts_may_still_practise(mode):
    _guard_min_live_equity(Settings(mode=mode), 10.0)


@pytest.mark.parametrize("balance", [0.0, None])
def test_empty_live_account_is_refused_not_seeded_from_config(monkeypatch, balance):
    """Regression (PR #39 review): a $0 or unreadable live balance fell back to
    start_equity ($1000), so the minimum-equity guard let it trade."""
    import maya.check_connection as check
    from maya.check_connection import ConnectionReport
    from maya.run import _startup_reconciliation

    monkeypatch.setattr(check, "run_diagnostics", lambda s: ConnectionReport(
        ok=True, mode="live", symbol="BTCUSDT", usdt_balance=balance))
    live = Settings(mode=RunMode.LIVE, live_confirm="I_UNDERSTAND_THE_RISK",
                    binance_api_key="k", binance_api_secret="s", start_equity=1000)
    equity = _startup_reconciliation(live)
    assert equity == 0.0
    with pytest.raises(SystemExit):
        _guard_min_live_equity(live, equity)
