"""Volatility-targeted trend: sized trades must carry their own costs.

Weighting is where a backtest can lie most quietly — scale the winners up and
leave the fees at unit size, or look one bar ahead for the volatility. These
tests pin both, plus the prior-test floor that keeps a fresh registry from
judging a test against a lower bar than the real history earned.
"""
from __future__ import annotations

import math

import pytest

from maya.data.models import Candle
from maya.research.costs import TAKER, Sample
from maya.research.harness import Hypothesis, ResearchData, excess_returns, run_research
from maya.research.hypotheses import (
    CATALOG,
    VOL_MAX_WEIGHT,
    VOL_TARGET_ANNUAL,
    realised_daily_vol,
    trend_samples,
    vol_weight,
    voltarget_trend_samples,
)
from maya.research.registry import HypothesisRegistry
from maya.research.stats import corrected_threshold

DAY = 86_400_000


def _daily(closes: list[float]) -> list[Candle]:
    """Invented daily series from a list of closes."""
    return [Candle(timestamp=i * DAY, open=c, high=c, low=c, close=c, volume=1)
            for i, c in enumerate(closes)]


def _zigzag(n: int, start: float = 100.0, step: float = 0.02, drift: float = 0.004):
    """A trending series with day-to-day noise, so the signal fires and vol > 0."""
    out, px = [], start
    for i in range(n):
        px *= 1 + drift + (step if i % 2 else -step)
        out.append(px)
    return out


# -- Sample.weight ------------------------------------------------------------ #
def test_weight_defaults_to_one_so_earlier_results_are_unchanged():
    assert Sample(0, 0.01).weight == 1.0


@pytest.mark.parametrize("bad", [0.0, -1.0])
def test_non_positive_weight_is_refused(bad):
    with pytest.raises(ValueError):
        Sample(0, 0.01, weight=bad)


def test_weight_scales_costs_not_just_the_gross_return():
    """A 2x position pays 2x the round trip; weighting only the gross would
    double the winnings and hide half the fees."""
    from maya.research.harness import _base_report

    hyp = Hypothesis("w", "", lambda d: [])
    gross = 0.0050                                     # 50 bps
    rep, _, net = _base_report(hyp, "research", [Sample(0, gross, weight=2.0)], seed=7)
    expected = 2.0 * (gross - TAKER.round_trip_bps / 10_000)
    assert net == [pytest.approx(expected)]
    assert rep.mean_gross_bps == pytest.approx(100.0)
    assert rep.mean_net_bps == pytest.approx(expected * 10_000)


def test_buy_and_hold_hurdle_scales_with_weight():
    drift = {"BTCUSDT": 1e-10}                         # per ms
    hold = 7 * DAY
    s1 = Sample(0, 0.0, "BTCUSDT", 1, hold, weight=1.0)
    s2 = Sample(0, 0.0, "BTCUSDT", 1, hold, weight=2.0)
    (e1,) = excess_returns([s1], [0.0], drift)
    (e2,) = excess_returns([s2], [0.0], drift)
    assert e2 == pytest.approx(2 * e1)


# -- realised vol and sizing --------------------------------------------------- #
def test_realised_vol_matches_the_sample_std_of_daily_returns():
    closes = _zigzag(40)
    cs = _daily(closes)
    rets = [closes[k] / closes[k - 1] - 1 for k in range(10, 40)]   # 30 returns to bar 39
    m = sum(rets) / len(rets)
    want = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))
    assert realised_daily_vol(cs, 39) == pytest.approx(want)


def test_realised_vol_uses_no_data_after_entry():
    """Changing every candle after the entry bar must not change the size."""
    a = _daily(_zigzag(60))
    b = a[:41] + [Candle(c.timestamp, 1, 1, 1, 1, 1) for c in a[41:]]
    assert realised_daily_vol(a, 40) == realised_daily_vol(b, 40)


def test_realised_vol_needs_a_full_lookback_and_good_prices():
    cs = _daily(_zigzag(40))
    assert realised_daily_vol(cs, 29) is None                    # one short
    flat = _daily([100.0] * 40)
    assert realised_daily_vol(flat, 39) is None                  # zero variance
    bad = _daily(_zigzag(40))
    bad[20] = Candle(bad[20].timestamp, 0, 0, 0, 0, 0)
    assert realised_daily_vol(bad, 39) is None


def test_weight_hits_the_target_and_is_capped():
    target_daily = VOL_TARGET_ANNUAL / math.sqrt(365)
    assert vol_weight(target_daily) == pytest.approx(1.0)
    assert vol_weight(2 * target_daily) == pytest.approx(0.5)
    assert vol_weight(target_daily / 10) == VOL_MAX_WEIGHT        # quiet coin: capped


def test_voltarget_keeps_the_trend_trades_and_only_resizes_them():
    data = {"BTCUSDT": _daily(_zigzag(200))}
    base = trend_samples(data)
    sized = voltarget_trend_samples(data)
    assert len(base) > 5
    assert [(s.timestamp, s.direction, s.gross_return) for s in sized] == \
           [(s.timestamp, s.direction, s.gross_return) for s in base]
    assert all(0 < s.weight <= VOL_MAX_WEIGHT for s in sized)
    assert any(s.weight != 1.0 for s in sized)


def test_hypothesis_is_declared_on_the_pit_coins_and_window():
    hyp = CATALOG["trend_voltarget_pit"]
    pit = CATALOG["trend_30d_hold_7d_pit"]
    assert (hyp.timeframe, hyp.symbols, hyp.start, hyp.end, hyp.cost) == \
           (pit.timeframe, pit.symbols, pit.start, pit.end, pit.cost)


# -- the prior-test floor -------------------------------------------------------- #
def _flat_data():
    step = DAY // 4
    return ResearchData({"BTCUSDT": [
        Candle(timestamp=i * step, open=100, high=101, low=99, close=100, volume=10)
        for i in range(400 * 4)]})


def test_prior_tests_raise_the_bar_on_a_fresh_registry(tmp_path):
    reg = HypothesisRegistry(str(tmp_path / "j.db"))
    hyp = Hypothesis("x", "", lambda d: [Sample(c.timestamp, 0.001) for c in d["BTCUSDT"]])
    rep = run_research(hyp, _flat_data(), reg, prior_tests=17)
    assert rep.threshold == pytest.approx(corrected_threshold(18))


def test_prior_tests_never_lower_the_bar(tmp_path):
    reg = HypothesisRegistry(str(tmp_path / "j.db"))
    for i in range(3):
        reg.record(f"old{i}", "", 0.0, False, "invented earlier test")
    hyp = Hypothesis("x", "", lambda d: [Sample(c.timestamp, 0.001) for c in d["BTCUSDT"]])
    rep = run_research(hyp, _flat_data(), reg, prior_tests=1)
    assert rep.threshold == pytest.approx(corrected_threshold(4))


def test_negative_prior_tests_are_refused(tmp_path):
    reg = HypothesisRegistry(str(tmp_path / "j.db"))
    with pytest.raises(ValueError):
        run_research(Hypothesis("x", "", lambda d: []), _flat_data(), reg, prior_tests=-1)
