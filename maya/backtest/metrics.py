"""Performance metrics for the backtest gate (spec section 14.1).

Everything here operates on the *realized* equity curve (equity as of each
closed trade / each day), not a full mark-to-market intra-trade curve —
AccountState only updates ``equity`` on trade close, so drawdown between a
trade's entry and its close isn't captured. This is a known approximation:
worse-case intratrade drawdown will always be understated relative to a true
tick-by-tick equity curve.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class BacktestMetrics:
    trades: int
    win_rate: float
    profit_factor: float
    total_pnl_usdt: float
    start_equity: float
    end_equity: float
    max_drawdown_pct: float
    sharpe_annualized: float
    expectancy: float
    # Average win divided by average loss. None when nothing has lost yet:
    # there is no payoff to divide by, and Infinity is not a useful report.
    payoff_ratio: float | None = None
    # Win rate, in percent, that breaks even at ``payoff_ratio``.
    # ``100 / (1 + payoff)``. None when the payoff is unknown.
    breakeven_win_rate: float | None = None
    # Percent gain required to climb back to the peak after ``max_drawdown_pct``.
    # A 20% drawdown needs 25%. None when the drawdown wiped the account.
    recovery_gain_pct: float | None = None
    # Round-trip fees charged across all trades. PnL above is already net of
    # them; gross = total_pnl_usdt + total_fees.
    total_fees: float = 0.0
    # (day_start_ms, equity) per processed day, oldest first — for charts.
    equity_curve: list[tuple[int, float]] = field(default_factory=list)
    # Post-only simulation summary (ExecutionEngine.maker), or None.
    maker: dict | None = None

    @property
    def gross_pnl_usdt(self) -> float:
        return round(self.total_pnl_usdt + self.total_fees, 2)

    @property
    def fee_share_of_gross(self) -> float | None:
        """Fraction of the pre-fee profit the fees took (None if no gross profit)."""
        gross = self.total_pnl_usdt + self.total_fees
        return self.total_fees / gross if gross > 0 else None

    def passes_gate(self) -> dict[str, bool]:
        """Spec section 14.1 — the go/no-go criteria before paper trading."""
        return {
            "profit_factor > 1.5": self.profit_factor > 1.5,
            "max_drawdown < 20%": self.max_drawdown_pct < 20.0,
            "sharpe > 1.0 (annualized)": self.sharpe_annualized > 1.0,
            "trades >= 200": self.trades >= 200,
        }


def _max_drawdown_pct(equity_series: list[float]) -> float:
    if not equity_series:
        return 0.0
    peak = equity_series[0]
    max_dd = 0.0
    for e in equity_series:
        peak = max(peak, e)
        if peak > 0:
            max_dd = max(max_dd, (peak - e) / peak * 100)
    return max_dd


def payoff_and_breakeven(win_pnls: list[float], loss_pnls: list[float],
                         ) -> tuple[float | None, float | None]:
    """Payoff ratio and the win rate (percent) that breaks even at that payoff.

    Losses are passed as positive amounts (how much a loss cost). No losses
    means the ratio is undefined: a run of only winners does not tell you
    what win rate would pay for a loser. No wins against real losses is a
    payoff of 0, which breaks even only if every future trade wins.
    """
    if not loss_pnls:
        return None, None
    avg_loss = sum(loss_pnls) / len(loss_pnls)
    if avg_loss <= 0:
        return None, None
    avg_win = sum(win_pnls) / len(win_pnls) if win_pnls else 0.0
    payoff = avg_win / avg_loss
    return payoff, 100.0 / (1.0 + payoff)


def recovery_gain_pct(max_drawdown_pct: float) -> float | None:
    """Percent gain that gets back to the peak after a drawdown of this size.

    ``d / (1 - d)`` with ``d`` the drawdown as a fraction. 50% down needs
    100% up. A drawdown of the whole account has no finite recovery.
    """
    if max_drawdown_pct <= 0:
        return 0.0
    if max_drawdown_pct >= 100.0:
        return None
    dd = max_drawdown_pct / 100.0
    return dd / (1.0 - dd) * 100.0


def _sharpe_annualized(daily_returns: list[float]) -> float:
    if len(daily_returns) < 2:
        return 0.0
    mean = sum(daily_returns) / len(daily_returns)
    var = sum((r - mean) ** 2 for r in daily_returns) / (len(daily_returns) - 1)
    std = math.sqrt(var)
    if std == 0:
        return 0.0
    return (mean / std) * math.sqrt(365)


def compute_metrics(daily_equity: dict[int, float], trade_rows: list,
                     start_equity: float) -> BacktestMetrics:
    """
    daily_equity: {utc_day_start_ms: equity_as_of_that_day} — one point per
                  day the backtest actually processed a candle for.
    trade_rows:   sqlite3.Row objects from TradeJournal's `trades` table.
    """
    days_sorted = sorted(daily_equity)
    equity_series = [daily_equity[d] for d in days_sorted] or [start_equity]
    end_equity = equity_series[-1]

    daily_returns = []
    for prev, cur in zip(equity_series, equity_series[1:], strict=False):
        if prev > 0:
            daily_returns.append((cur - prev) / prev)

    n = len(trade_rows)
    wins = [r for r in trade_rows if r["result"] == "win"]
    losses = [r for r in trade_rows if r["result"] == "loss"]
    gross_profit = sum(r["pnl_usdt"] for r in wins)
    gross_loss = -sum(r["pnl_usdt"] for r in losses)
    total_pnl = sum(r["pnl_usdt"] for r in trade_rows)
    payoff, breakeven = payoff_and_breakeven(
        [r["pnl_usdt"] for r in wins], [abs(r["pnl_usdt"]) for r in losses])
    # The first recorded close can already be below the equity the run
    # started with. Measuring drawdown only inside the recorded points would
    # call that opening loss a flat curve and report no recovery needed.
    drawdown_series = equity_series
    if equity_series and equity_series[0] < start_equity:
        drawdown_series = [start_equity, *equity_series]
    drawdown = _max_drawdown_pct(drawdown_series)
    recover = recovery_gain_pct(drawdown)

    return BacktestMetrics(
        trades=n,
        win_rate=round(len(wins) / n * 100, 2) if n else 0.0,
        profit_factor=round(gross_profit / gross_loss, 2) if gross_loss else float("inf"),
        total_pnl_usdt=round(total_pnl, 2),
        start_equity=start_equity,
        end_equity=round(end_equity, 2),
        max_drawdown_pct=round(drawdown, 2),
        sharpe_annualized=round(_sharpe_annualized(daily_returns), 2),
        expectancy=round(total_pnl / n, 2) if n else 0.0,
        payoff_ratio=round(payoff, 2) if payoff is not None else None,
        breakeven_win_rate=round(breakeven, 2) if breakeven is not None else None,
        recovery_gain_pct=round(recover, 2) if recover is not None else None,
        total_fees=round(sum((r["fees_usdt"] or 0.0) for r in trade_rows
                             if "fees_usdt" in r.keys()), 2),
        equity_curve=[(d, daily_equity[d]) for d in days_sorted],
    )
