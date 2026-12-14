"""Regression pins for alternative-edge generators (no lookahead)."""
from __future__ import annotations

from maya.data.models import Candle
from maya.research import alt_edges


def _ramp(n: int = 80, start: float = 100.0, step: float = 1.0) -> list[Candle]:
    out = []
    for i in range(n):
        c = start + i * step
        out.append(Candle(timestamp=i * 3_600_000, open=c - 0.2, high=c + 0.5,
                          low=c - 0.5, close=c, volume=10, taker_buy_volume=5))
    return out


def test_donchian_excludes_current_bar_from_channel():
    """If the channel included the breakout bar, every rising series would
    always break its own high and the signal would be lookahead-tainted."""
    candles = _ramp(60, start=100, step=1)
    # Force a flat channel then a clear break on the last decision bar.
    for c in candles[10:48]:
        c.high, c.low, c.close = 110.0, 100.0, 105.0
    candles[48].high, candles[48].low, candles[48].close = 120.0, 100.0, 119.0
    samples = alt_edges.donchian_breakout({"BTCUSDT": candles}, channel=48, hold=1)
    assert samples  # breakout at i=48 is detected using highs of 0..47 only


def test_ts_mom_sma_long_on_uptrend():
    candles = _ramp(100, start=100, step=0.5)
    samples = alt_edges.ts_mom_sma({"BTCUSDT": candles}, lookback=48, hold=24)
    assert samples
    assert all(s.gross_return > 0 for s in samples)


def test_funding_carry_includes_payment_and_skips_missing_files(tmp_path, monkeypatch):
    monkeypatch.setattr(alt_edges, "_DATA", tmp_path)
    candles = _ramp(20)
    samples = alt_edges.funding_carry({"BTCUSDT": candles}, min_abs_rate=0.0, hold_bars=8)
    assert samples == []
    assert samples.notes and "missing funding" in samples.notes[0]


def test_donchian_scans_every_bar_not_every_hold():
    """Stepping by hold skipped most breakouts; cooldown must follow an entry."""
    candles = _ramp(100, start=100, step=0.0)
    # Flat channel, then two breakouts 5 bars apart — both must be visible to
    # the scanner; the second falls inside the first's hold cooldown.
    for c in candles[:48]:
        c.high, c.low, c.close = 101.0, 99.0, 100.0
    candles[48].high, candles[48].low, candles[48].close = 110.0, 99.0, 109.0
    candles[53].high, candles[53].low, candles[53].close = 120.0, 99.0, 119.0
    samples = alt_edges.donchian_breakout({"BTCUSDT": candles}, channel=48, hold=24)
    assert len(samples) == 1
    assert samples[0].timestamp == candles[48].timestamp


def test_months_covering_for_funding_vision():
    from maya.data.download import _months_covering
    assert _months_covering("2024-08-10", "2024-10-01") == [
        "2024-08", "2024-09", "2024-10"]
