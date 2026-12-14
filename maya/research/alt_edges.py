"""Non-CVD edge generators for the research harness.

Each generator is a fixed configuration used by a declared hypothesis id.
Parameters are chosen a priori from published crypto-momentum / breakout
practice; do not edit them after seeing a research result — register a new id.

No lookahead: signals at bar ``i`` use only ``candles[: i + 1]`` (Donchian
channels exclude the current bar's high/low). Holds are non-overlapping so
trade count is not inflated by correlated samples.
"""
from __future__ import annotations

import csv
from pathlib import Path

from maya.backtest.funding import FundingSchedule
from maya.data.models import Candle
from maya.research.costs import Sample, SampleList
from maya.signals.oscillators import sma, true_range

_DATA = Path(__file__).resolve().parents[2] / "data"

# Set by the research CLI before ``generate`` so funding files match the
# candle venue and ``--start``/``--end`` window (not a hardcoded path list).
_FUNDING_CTX: dict[str, str] = {
    "venue": "binance",
    "start": "2024-08-10",
    "end": "2026-08-09",
}


def configure_funding(*, venue: str, start: str, end: str) -> None:
    """Bind funding CSV lookup to the candle source about to be tested."""
    _FUNDING_CTX["venue"] = venue
    _FUNDING_CTX["start"] = start
    _FUNDING_CTX["end"] = end


def _forward_return(candles: list[Candle], i: int, horizon: int) -> float | None:
    j = i + horizon
    if j >= len(candles) or candles[i].close <= 0:
        return None
    return candles[j].close / candles[i].close - 1.0


def _closes(candles: list[Candle]) -> list[float]:
    return [c.close for c in candles]


def ts_mom_sma(data: dict[str, list[Candle]], lookback: int, hold: int) -> list[Sample]:
    """Long when close > SMA(lookback), short when below; non-overlapping holds."""
    out: list[Sample] = []
    for candles in data.values():
        closes = _closes(candles)
        i = lookback - 1
        while i + hold < len(candles):
            avg = sma(closes[: i + 1], lookback)
            fwd = _forward_return(candles, i, hold)
            if avg is None or fwd is None or candles[i].close == avg:
                i += hold
                continue
            signed = fwd if candles[i].close > avg else -fwd
            out.append(Sample(candles[i].timestamp, signed))
            i += hold
    return out


def ts_mom_past_return(data: dict[str, list[Candle]], lookback: int,
                       hold: int) -> list[Sample]:
    """Sign of the past ``lookback``-bar return; non-overlapping holds."""
    out: list[Sample] = []
    for candles in data.values():
        i = lookback
        while i + hold < len(candles):
            past = candles[i - lookback].close
            if past <= 0:
                i += hold
                continue
            past_ret = candles[i].close / past - 1.0
            fwd = _forward_return(candles, i, hold)
            if fwd is None or past_ret == 0:
                i += hold
                continue
            out.append(Sample(candles[i].timestamp, fwd if past_ret > 0 else -fwd))
            i += hold
    return out


def donchian_breakout(data: dict[str, list[Candle]], channel: int,
                      hold: int) -> list[Sample]:
    """Turtle-style breakout of the prior ``channel`` bars (current bar excluded).

    Scans every bar; after an entry the next ``hold`` bars are skipped so
    samples stay non-overlapping. Checking only every ``hold`` bars would
    miss most breakouts.
    """
    out: list[Sample] = []
    for candles in data.values():
        next_i = channel
        i = channel
        while i + hold < len(candles):
            if i < next_i:
                i += 1
                continue
            window = candles[i - channel: i]  # excludes candles[i]
            hi = max(c.high for c in window)
            lo = min(c.low for c in window)
            close = candles[i].close
            fwd = _forward_return(candles, i, hold)
            if fwd is None:
                i += 1
                continue
            if close > hi:
                out.append(Sample(candles[i].timestamp, fwd))
                next_i = i + hold
            elif close < lo:
                out.append(Sample(candles[i].timestamp, -fwd))
                next_i = i + hold
            i += 1
    return out


def cross_sectional_mom(data: dict[str, list[Candle]], lookback: int,
                        hold: int) -> list[Sample]:
    """Long the strongest past-return symbol, short the weakest; equal weight.

    Requires at least two symbols with a shared timestamp. One sample per
    rebalance is the average of the long and short legs' signed returns.
    """
    if len(data) < 2:
        return SampleList(notes=["cross-sectional mom needs >= 2 symbols"])

    by_ts: dict[int, dict[str, Candle]] = {}
    for symbol, candles in data.items():
        for c in candles:
            by_ts.setdefault(c.timestamp, {})[symbol] = c
    times = sorted(t for t, m in by_ts.items() if len(m) == len(data))
    if len(times) < lookback + hold + 1:
        return []

    # Index per symbol for forward returns on that symbol's series.
    idx = {s: {c.timestamp: i for i, c in enumerate(cs)} for s, cs in data.items()}
    out: list[Sample] = []
    pos = lookback
    while pos + hold < len(times):
        t = times[pos]
        t_past = times[pos - lookback]
        scores: dict[str, float] = {}
        for symbol in data:
            c0 = by_ts[t_past].get(symbol)
            c1 = by_ts[t].get(symbol)
            if c0 is None or c1 is None or c0.close <= 0:
                break
            scores[symbol] = c1.close / c0.close - 1.0
        else:
            if len(scores) == len(data):
                ranked = sorted(scores, key=scores.get)
                weak, strong = ranked[0], ranked[-1]
                if scores[strong] != scores[weak]:
                    legs = []
                    for symbol, sign in ((strong, 1.0), (weak, -1.0)):
                        i = idx[symbol][t]
                        fwd = _forward_return(data[symbol], i, hold)
                        if fwd is None:
                            break
                        legs.append(sign * fwd)
                    else:
                        out.append(Sample(t, sum(legs) / 2.0))
        pos += hold
    return out


def donchian_fade(data: dict[str, list[Candle]], channel: int,
                  hold: int) -> list[Sample]:
    """Fade a close beyond the prior ``channel`` bars (current bar excluded)."""
    out: list[Sample] = []
    for candles in data.values():
        next_i = channel
        i = channel
        while i + hold < len(candles):
            if i < next_i:
                i += 1
                continue
            window = candles[i - channel: i]
            hi = max(c.high for c in window)
            lo = min(c.low for c in window)
            close = candles[i].close
            fwd = _forward_return(candles, i, hold)
            if fwd is None:
                i += 1
                continue
            if close > hi:
                out.append(Sample(candles[i].timestamp, -fwd))
                next_i = i + hold
            elif close < lo:
                out.append(Sample(candles[i].timestamp, fwd))
                next_i = i + hold
            i += 1
    return out


def _atr_series(candles: list[Candle], length: int) -> list[float | None]:
    """ATR at each index (None until warm); O(n) Wilder pass."""
    out: list[float | None] = [None] * len(candles)
    if len(candles) < length + 1:
        return out
    trs = [true_range(candles[i], candles[i - 1]) for i in range(1, len(candles))]
    # trs[k] belongs to candles[k+1]
    value = sum(trs[:length]) / length
    out[length] = value
    for i in range(length, len(trs)):
        value = (value * (length - 1) + trs[i]) / length
        out[i + 1] = value
    return out


def atr_compress_breakout(data: dict[str, list[Candle]], atr_len: int,
                          compress_lookback: int, hold: int) -> list[Sample]:
    """Trade a Donchian breakout only when ATR/close is at a ``compress_lookback`` low.

    Scans every bar; cooldown of ``hold`` bars after each entry.
    """
    out: list[Sample] = []
    channel = 20
    for candles in data.values():
        atrs = _atr_series(candles, atr_len)
        start = max(atr_len + 1, compress_lookback, channel)
        next_i = start
        i = start
        while i + hold < len(candles):
            if i < next_i:
                i += 1
                continue
            vols = []
            ok = True
            for j in range(i - compress_lookback + 1, i + 1):
                a = atrs[j]
                if a is None or candles[j].close <= 0:
                    ok = False
                    break
                vols.append(a / candles[j].close)
            if not ok or not vols:
                i += 1
                continue
            # Compression: current vol is the lowest in the window.
            if vols[-1] > min(vols) + 1e-15:
                i += 1
                continue
            window = candles[i - channel: i]
            hi = max(c.high for c in window)
            lo = min(c.low for c in window)
            close = candles[i].close
            fwd = _forward_return(candles, i, hold)
            if fwd is None:
                i += 1
                continue
            if close > hi:
                out.append(Sample(candles[i].timestamp, fwd))
                next_i = i + hold
            elif close < lo:
                out.append(Sample(candles[i].timestamp, -fwd))
                next_i = i + hold
            i += 1
    return out


def _load_funding(symbol: str) -> list[tuple[int, float]]:
    coin = symbol.upper().replace("USDT", "").replace("USDC", "").replace("USD", "")
    coin = coin.replace("/", "")
    venue = _FUNDING_CTX["venue"]
    start, end = _FUNDING_CTX["start"], _FUNDING_CTX["end"]
    if venue == "hyperliquid":
        path = _DATA / f"hl_funding_{coin}_{start}_{end}.csv"
    else:
        path = _DATA / f"funding_{symbol}_{start}_{end}.csv"
    if not path.exists():
        return []
    with open(path, newline="") as f:
        return [(int(r["funding_time"]), float(r["funding_rate"]))
                for r in csv.DictReader(f)]


def ts_mom_with_funding(data: dict[str, list[Candle]], lookback: int,
                        hold: int, min_abs_rate: float = 0.0) -> list[Sample]:
    """Monthly-style TS mom, taken only when settled funding agrees with the side.

    Long only if funding <= -min_abs_rate (longs receive or flat); short only if
    funding >= min_abs_rate. Gross is price return only (funding not added), so
    agreement is a filter, not double-counted income.
    """
    out = SampleList()
    missing = []
    for symbol, candles in data.items():
        rows = _load_funding(symbol)
        if not rows:
            missing.append(symbol)
            continue
        sched = FundingSchedule(rows)
        i = lookback
        while i + hold < len(candles):
            past = candles[i - lookback].close
            if past <= 0:
                i += hold
                continue
            past_ret = candles[i].close / past - 1.0
            fwd = _forward_return(candles, i, hold)
            if fwd is None or past_ret == 0:
                i += hold
                continue
            want_long = past_ret > 0
            rate = sched.rate_at(candles[i].timestamp)
            if want_long and rate > -min_abs_rate:
                i += hold
                continue
            if (not want_long) and rate < min_abs_rate:
                i += hold
                continue
            out.append(Sample(candles[i].timestamp, fwd if want_long else -fwd))
            i += hold
    if missing:
        out.notes.append(f"missing funding files for {', '.join(missing)}")
    return out


def _bar_ms(candles: list[Candle]) -> int:
    """Infer bar width from the first gap; fall back to 1h."""
    if len(candles) >= 2:
        gap = candles[1].timestamp - candles[0].timestamp
        if gap > 0:
            return gap
    return 3_600_000


def _floor_to_bar(t: int, bar_ms: int) -> int:
    """Map a settlement a few ms after the hour onto that bar's open time.

    HL (and some Binance) ``fundingTime`` values land slightly after the
    boundary; comparing them raw against candle opens skips a bar or mis-accrues.
    """
    return (t // bar_ms) * bar_ms


def funding_carry(data: dict[str, list[Candle]], min_abs_rate: float,
                  hold_bars: int) -> list[Sample]:
    """Fade funding payers; non-overlapping holds; accrue later settlements.

    Signal: at a settled funding with ``|rate| >= min_abs_rate``, enter on the
    first candle at or after that time (short if rate > 0, long if rate < 0).
    The triggering settlement is *not* credited — the position opens after it.
    Gross = signed close-to-close over ``hold_bars`` plus the sum of funding
    rates settled strictly after entry and at or before exit (sign-aligned so
    the fading side receives positive rates). Samples do not overlap: the next
    entry is only considered after the previous hold ends. That matters on
    Hyperliquid, where funding is hourly.

    Settlement times are floored to the candle grid before matching so a
    fundingTime a few ms after the hour does not skip a bar or drop accrual.
    """
    out = SampleList()
    missing = []
    for symbol, candles in data.items():
        rows = _load_funding(symbol)
        if not rows:
            missing.append(symbol)
            continue
        ts = [c.timestamp for c in candles]
        bar = _bar_ms(candles)
        next_i = 0
        for funding_time, rate in rows:
            if abs(rate) < min_abs_rate or rate == 0:
                continue
            signal_ts = _floor_to_bar(funding_time, bar)
            i = _first_at_or_after(ts, signal_ts)
            if i is None or i < next_i or i + hold_bars >= len(candles):
                continue
            fwd = _forward_return(candles, i, hold_bars)
            if fwd is None:
                continue
            entry_ts = candles[i].timestamp
            exit_ts = candles[i + hold_bars].timestamp
            # Settlements after we are in, through the exit bar (floored).
            accrued = sum(
                r for t, r in rows
                if entry_ts < _floor_to_bar(t, bar) <= exit_ts)
            # Positive accrued funding pays longs / pays us when short.
            short = rate > 0
            signed_px = -fwd if short else fwd
            fund_pnl = accrued if short else -accrued
            out.append(Sample(entry_ts, signed_px + fund_pnl))
            next_i = i + hold_bars
    if missing:
        out.notes.append(f"missing funding files for {', '.join(missing)}")
    return out


def _first_at_or_after(timestamps: list[int], t: int) -> int | None:
    lo, hi = 0, len(timestamps)
    while lo < hi:
        mid = (lo + hi) // 2
        if timestamps[mid] < t:
            lo = mid + 1
        else:
            hi = mid
    return lo if lo < len(timestamps) else None
