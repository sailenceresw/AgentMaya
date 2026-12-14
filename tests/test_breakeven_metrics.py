"""Win rate alone misleads: these pin the numbers that put it in context."""
from __future__ import annotations

import pytest

from maya.backtest.metrics import breakeven_win_rate_pct, recovery_needed_pct


def test_small_wins_big_losses_need_a_very_high_win_rate():
    assert breakeven_win_rate_pct(100, 500) == pytest.approx(83.333, abs=0.001)


def test_three_to_one_payoff_breaks_even_at_a_quarter():
    assert breakeven_win_rate_pct(300, 100) == pytest.approx(25.0)


@pytest.mark.parametrize("avg_win,avg_loss", [(0, 100), (100, 0), (0, 0)])
def test_breakeven_unknown_with_one_side_missing(avg_win, avg_loss):
    assert breakeven_win_rate_pct(avg_win, avg_loss) is None


@pytest.mark.parametrize("drawdown,gain", [(0, 0), (20, 25), (50, 100), (90, 900)])
def test_recovery_needed(drawdown, gain):
    assert recovery_needed_pct(drawdown) == pytest.approx(gain)


def test_total_loss_cannot_be_recovered():
    assert recovery_needed_pct(100) is None
