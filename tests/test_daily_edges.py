"""Daily-edge generators use only prior bars (no lookahead)."""
from __future__ import annotations

from maya.data.models import Candle
from maya.research import daily_edges


def _series(n: int = 40, funding: float = 0.0001) -> list[Candle]:
    out = []
    for i in range(n):
        px = 100 + i
        out.append(Candle(timestamp=1_600_000_000_000 + i * 86_400_000,
                          open=px, high=px + 1, low=px - 1, close=px,
                          volume=1e6, taker_buy_volume=funding))
    return out


def test_breakout_uses_prior_window_only():
    candles = _series(30)
    # Flat then clear upside break on bar 20.
    for c in candles[:20]:
        c.high, c.low, c.close = 110, 90, 100
    candles[20].high, candles[20].low, candles[20].close = 120, 90, 119
    samples = daily_edges.breakout_20d_daily(
        {"BTCUSDT": candles}, lookback=20, hold=1, symbols=("BTCUSDT",))
    assert samples and samples[0].timestamp == candles[20].timestamp


def test_funding_rank_needs_broad_book():
    # Two names only — below min_names, expect no trades.
    data = {"AAAUSDT": _series(), "BBBUSDT": _series(funding=-0.0001)}
    assert daily_edges.xs_funding_rank_weekly(data, top_n=1, min_names=20) == []
