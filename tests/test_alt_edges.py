"""Regression pins for alternative-edge generators (no lookahead)."""
from __future__ import annotations

import pytest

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
    alt_edges.configure_funding(venue="binance", start="2024-08-10", end="2026-08-09")
    candles = _ramp(20)
    samples = alt_edges.funding_carry({"BTCUSDT": candles}, min_abs_rate=0.0, hold_bars=8)
    assert samples == []
    assert samples.notes and "missing funding" in samples.notes[0]


def test_load_funding_uses_configured_venue_and_window(tmp_path, monkeypatch):
    """HL carry must not silently read a Binance funding CSV."""
    monkeypatch.setattr(alt_edges, "_DATA", tmp_path)
    start, end = "2026-05-20", "2026-12-14"
    (tmp_path / f"funding_BTCUSDT_{start}_{end}.csv").write_text(
        "funding_time,funding_rate\n0,0.001\n")
    (tmp_path / f"hl_funding_BTC_{start}_{end}.csv").write_text(
        "funding_time,funding_rate\n3600000,0.002\n")
    alt_edges.configure_funding(venue="hyperliquid", start=start, end=end)
    rows = alt_edges._load_funding("BTCUSDT")
    assert rows == [(3_600_000, 0.002)]
    alt_edges.configure_funding(venue="binance", start=start, end=end)
    assert alt_edges._load_funding("BTCUSDT") == [(0, 0.001)]


def test_funding_carry_non_overlap_and_no_pre_entry_credit(tmp_path, monkeypatch):
    """Hourly HL funding must not spawn overlapping holds or credit the trigger."""
    monkeypatch.setattr(alt_edges, "_DATA", tmp_path)
    alt_edges.configure_funding(venue="hyperliquid", start="2026-05-20", end="2026-12-14")
    candles = _ramp(40, start=100.0, step=0.0)  # flat price → px PnL 0
    # Trigger at t=0; next settlements every hour. Hold 8 bars.
    lines = ["funding_time,funding_rate"]
    for i in range(0, 24):
        lines.append(f"{i * 3_600_000},0.001")
    (tmp_path / "hl_funding_BTC_2026-05-20_2026-12-14.csv").write_text("\n".join(lines) + "\n")
    samples = alt_edges.funding_carry({"BTCUSDT": candles}, min_abs_rate=0.0, hold_bars=8)
    # Hourly triggers inside a hold are skipped; non-overlapping entries at 0/8/16.
    assert [s.timestamp for s in samples] == [0, 28_800_000, 57_600_000]
    # Trigger settlement itself is not credited — only later rates in the hold.
    assert samples[0].gross_return == pytest.approx(0.008)  # 8 × 0.001 after entry
    assert samples[1].gross_return == pytest.approx(0.008)
    assert samples[2].gross_return == pytest.approx(0.007)  # only 7 later rows left


def test_funding_carry_floors_settlements_a_few_ms_after_the_hour(tmp_path, monkeypatch):
    """HL fundingTime often lands just after the bar open; must not skip the bar."""
    monkeypatch.setattr(alt_edges, "_DATA", tmp_path)
    alt_edges.configure_funding(venue="hyperliquid", start="2026-05-20", end="2026-12-14")
    candles = _ramp(20, start=100.0, step=0.0)
    # Settlement 5ms after bar 0 open — raw compare would enter at bar 1.
    (tmp_path / "hl_funding_BTC_2026-05-20_2026-12-14.csv").write_text(
        "funding_time,funding_rate\n"
        "5,0.001\n"
        "3600005,0.001\n"
        "7200005,0.001\n"
        "10800005,0.001\n"
        "14400005,0.001\n"
        "18000005,0.001\n"
        "21600005,0.001\n"
        "25200005,0.001\n"
        "28800005,0.001\n")
    samples = alt_edges.funding_carry({"BTCUSDT": candles}, min_abs_rate=0.0, hold_bars=8)
    assert samples and samples[0].timestamp == 0
    # Trigger at floor(5)=0 not credited; eight later floored hours accrue.
    assert samples[0].gross_return == pytest.approx(0.008)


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
