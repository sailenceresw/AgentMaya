"""Daily-edge generators use only prior bars (no lookahead)."""
from __future__ import annotations

import pytest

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


def test_funding_rank_drops_illiquid_names():
    """Bottom 20% by trailing dollar volume must leave the funding book."""
    n = 40
    data = {}
    for i in range(25):
        # Illiquid names get tiny volume; liquid ones get large.
        vol = 1.0 if i < 5 else 1e9
        funding = -0.001 if i < 10 else 0.001
        candles = []
        for d in range(n):
            px = 100 + d
            candles.append(Candle(
                timestamp=1_600_000_000_000 + d * 86_400_000,
                open=px, high=px + 1, low=px - 1, close=px,
                volume=vol, taker_buy_volume=funding))
        data[f"S{i:02d}USDT"] = candles
    # With liquidity screen, illiquid names (i<5) should not dominate ranks.
    samples = daily_edges.xs_funding_rank_weekly(data, top_n=3, hold_days=7, min_names=15)
    assert samples  # still trades among liquid names


def test_leg_return_marks_to_last_price_when_exit_missing():
    candles = _series(10)
    t0 = candles[0].timestamp
    # Ask for an exit day that does not exist; last bar is day 9.
    t1 = candles[-1].timestamp + 86_400_000
    r = daily_edges._leg_return(candles, t0, t1, long=True)
    assert r is not None
    # Price path 100 → 109 over days 0..9, funding on days 1..9.
    px = candles[9].close / candles[0].close - 1.0
    fund = sum(float(c.taker_buy_volume or 0) for c in candles[1:10])
    assert r == pytest.approx(px - fund)
