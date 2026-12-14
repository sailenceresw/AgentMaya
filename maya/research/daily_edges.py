"""Daily / weekly edges from published crypto-perp research.

Data: Robot Wealth Binance USD-M daily panel (2019-09 → 2024-02), used with
attribution. These generators implement *fixed* rules inspired by public
results (Treo funding-rank / slow trend; Robot Wealth carry+breakout features)
— not tuned on this file after seeing Maya's harness output.

Spot–perp cash-and-carry needs spot inventory Maya does not hold; that
strategy is listed as blocked in the catalogue.
"""
from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

from maya.data.models import Candle
from maya.research.costs import Sample, SampleList

_DATA = Path(__file__).resolve().parents[2] / "data" / "binance_perp_daily.csv"
_DAY_MS = 86_400_000


def _parse_day(s: str) -> date:
    return date.fromisoformat(s[:10])


def load_daily_panel(path: Path | None = None,
                     min_history: int = 40) -> dict[str, list[Candle]]:
    """``{symbol: candles ascending}`` with funding stuffed into unused field.

    ``Candle.taker_buy_volume`` is overloaded as the day's funding rate so we
    do not need a second structure. Callers that need CVD must not use this.
    """
    path = path or _DATA
    if not path.exists():
        raise FileNotFoundError(
            f"missing {path}; download from Robot Wealth binance_perp_daily.csv")
    by_sym: dict[str, list[Candle]] = defaultdict(list)
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            d = _parse_day(row["date"])
            ts = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)
            by_sym[row["ticker"]].append(Candle(
                timestamp=ts,
                open=float(row["open"]), high=float(row["high"]),
                low=float(row["low"]), close=float(row["close"]),
                volume=float(row["dollar_volume"]),
                taker_buy_volume=float(row["funding_rate"]),
            ))
    return {s: cs for s, cs in by_sym.items() if len(cs) >= min_history}


def panel_as_research_data(path: Path | None = None) -> dict[str, list[Candle]]:
    return load_daily_panel(path)


def _idx(candles: list[Candle]) -> dict[int, int]:
    return {c.timestamp: i for i, c in enumerate(candles)}


def _trailing_avg_volume(candles: list[Candle], i: int, lookback: int = 30) -> float | None:
    """Mean dollar volume over ``lookback`` bars ending at ``i`` (inclusive)."""
    start = max(0, i - lookback + 1)
    window = candles[start: i + 1]
    if len(window) < max(5, lookback // 2):
        return None
    return sum(c.volume for c in window) / len(window)


def _liquid_book(panel: dict[str, list[Candle]], book: dict[str, Candle],
                 t0: int, *, drop_bottom_frac: float = 0.20
                 ) -> dict[str, Candle]:
    """Drop the least-liquid names by trailing 30d dollar volume.

    Matches the Robot Wealth / Treo practice of ranking only among liquid
    perps: remove the bottom ``drop_bottom_frac`` by trailing volume before
    funding ranks are taken.
    """
    vols: list[tuple[str, float]] = []
    for sym in book:
        candles = panel.get(sym)
        if not candles:
            continue
        ix = _idx(candles)
        if t0 not in ix:
            continue
        avg = _trailing_avg_volume(candles, ix[t0])
        if avg is None:
            continue
        vols.append((sym, avg))
    if len(vols) < 2:
        return {}
    vols.sort(key=lambda kv: kv[1])
    cut = int(len(vols) * drop_bottom_frac)
    kept = {sym for sym, _ in vols[cut:]}
    return {sym: book[sym] for sym in kept if sym in book}


def xs_funding_rank_weekly(data: dict[str, list[Candle]] | None = None,
                           top_n: int = 10, hold_days: int = 7,
                           min_names: int = 20) -> list[Sample]:
    """Each week: long the ``top_n`` lowest-funding names, short the ``top_n`` highest.

    Gross return is the equal-weight average of long and short legs over
    ``hold_days``, including funding PnL (long pays when rate > 0). The book
    is screened for liquidity (bottom 20% by 30d dollar volume removed) before
    ranking. A selected name missing the exit day is marked to its last
    available close at or before exit — not dropped from the average.
    """
    panel = data if data is not None else load_daily_panel()
    # Align on calendar days present for enough names.
    by_day: dict[int, dict[str, Candle]] = defaultdict(dict)
    for sym, candles in panel.items():
        for c in candles:
            by_day[c.timestamp][sym] = c
    days = sorted(t for t, m in by_day.items() if len(m) >= min_names)
    if len(days) < hold_days + 2:
        return []

    out: list[Sample] = []
    pos = 0
    while pos + hold_days < len(days):
        t0 = days[pos]
        t1 = days[pos + hold_days]
        book = _liquid_book(panel, by_day[t0], t0)
        if len(book) < min_names:
            pos += hold_days
            continue
        # Rank by that day's funding (stored in taker_buy_volume).
        ranked = sorted(book.items(), key=lambda kv: float(kv[1].taker_buy_volume or 0.0))
        if len(ranked) < 2 * top_n:
            pos += hold_days
            continue
        longs = [s for s, _ in ranked[:top_n]]
        shorts = [s for s, _ in ranked[-top_n:]]
        legs: list[float] = []
        for sym in longs:
            r = _leg_return(panel[sym], t0, t1, long=True)
            if r is not None:
                legs.append(r)
        for sym in shorts:
            r = _leg_return(panel[sym], t0, t1, long=False)
            if r is not None:
                legs.append(r)
        if len(legs) >= max(4, top_n):  # need a usable book
            out.append(Sample(t0, sum(legs) / len(legs)))
        pos += hold_days
    return out


def _leg_return(candles: list[Candle], t0: int, t1: int, *, long: bool) -> float | None:
    ix = _idx(candles)
    if t0 not in ix:
        return None
    i0 = ix[t0]
    if t1 in ix:
        i1 = ix[t1]
    else:
        # Delist / missing exit day: mark to last close at or before t1.
        i1 = None
        for j in range(len(candles) - 1, i0, -1):
            if candles[j].timestamp <= t1:
                i1 = j
                break
        if i1 is None:
            return None
    if candles[i0].close <= 0:
        return None
    px = candles[i1].close / candles[i0].close - 1.0
    # Funding over (i0, i1] — known after each day closes; we enter at t0 close
    # so we collect funding from the next day through t1.
    fund = 0.0
    for j in range(i0 + 1, i1 + 1):
        fund += float(candles[j].taker_buy_volume or 0.0)
    if long:
        return px - fund   # long pays positive funding
    return -px + fund      # short receives positive funding


def btc_trend_mom_daily(data: dict[str, list[Candle]] | None = None,
                        sma_len: int = 100, mom_len: int = 10,
                        hold: int = 5) -> list[Sample]:
    """Long BTC only when close > SMA(sma_len) and mom_len return > 0; else flat.

    Inspired by Treo's market filter (BTC under 100d SMA → cut risk). We take
    no short leg here — flat when the filter fails — so samples are long-only
    non-overlapping holds.
    """
    panel = data if data is not None else load_daily_panel()
    candles = panel.get("BTCUSDT") or panel.get("BTC")
    if not candles or len(candles) < sma_len + hold + 2:
        return SampleList(notes=["BTCUSDT missing from daily panel"])
    closes = [c.close for c in candles]
    out: list[Sample] = []
    i = sma_len
    while i + hold < len(candles):
        window = closes[i - sma_len + 1: i + 1]
        sma = sum(window) / sma_len
        mom = closes[i] / closes[i - mom_len] - 1.0 if closes[i - mom_len] > 0 else 0.0
        if closes[i] > sma and mom > 0:
            fwd = candles[i + hold].close / candles[i].close - 1.0
            # Funding while long over the hold.
            fund = sum(float(candles[j].taker_buy_volume or 0.0)
                       for j in range(i + 1, i + hold + 1))
            out.append(Sample(candles[i].timestamp, fwd - fund))
            i += hold
        else:
            i += 1
    return out


def breakout_20d_daily(data: dict[str, list[Candle]] | None = None,
                       lookback: int = 20, hold: int = 5,
                       symbols: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
                       ) -> list[Sample]:
    """Long a close above the prior ``lookback`` high; short below the prior low."""
    panel = data if data is not None else load_daily_panel()
    out: list[Sample] = []
    for sym in symbols:
        candles = panel.get(sym)
        if not candles:
            continue
        i = lookback
        while i + hold < len(candles):
            prior = candles[i - lookback: i]
            hi = max(c.high for c in prior)
            lo = min(c.low for c in prior)
            close = candles[i].close
            fwd = candles[i + hold].close / close - 1.0 if close > 0 else None
            if fwd is None:
                i += 1
                continue
            fund = sum(float(candles[j].taker_buy_volume or 0.0)
                       for j in range(i + 1, i + hold + 1))
            if close > hi:
                out.append(Sample(candles[i].timestamp, fwd - fund))
                i += hold
            elif close < lo:
                out.append(Sample(candles[i].timestamp, -fwd + fund))
                i += hold
            else:
                i += 1
    return out
