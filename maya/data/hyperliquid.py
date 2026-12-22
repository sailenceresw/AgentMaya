"""Hyperliquid public ``info`` history for research and offline backtests.

Candles: ``candleSnapshot`` (OHLCV only — no taker-buy split, so CVD
generators cannot run on this feed). Funding: ``fundingHistory``.

The public API retains a few thousand candles per coin/interval (about seven
months of 1h bars as of late 2026). That is shorter than the Binance dump
window; the research CLI still applies the 120-day holdout, so the research
slice is whatever remains before that fence.
"""
from __future__ import annotations

import csv
import json
import time
import urllib.request
from pathlib import Path

from loguru import logger

from maya.data.models import Candle

HL_INFO_URL = "https://api.hyperliquid.xyz/info"
_MAX_PAGE = 900  # hours (or bars) per request; API caps around 1000


def _post(body: dict, timeout: float = 60.0) -> object:
    req = urllib.request.Request(
        HL_INFO_URL, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def to_hl_coin(symbol: str) -> str:
    """``BTCUSDT`` / ``BTC`` → ``BTC``."""
    s = symbol.upper().replace("/", "")
    for suffix in ("USDT", "USD", "USDC"):
        if s.endswith(suffix) and len(s) > len(suffix):
            return s[:-len(suffix)]
    return s


def hl_klines_cache_path(coin: str, interval: str, start: str, end: str) -> str:
    return f"data/hl_klines_{coin}_{interval}_{start}_{end}.csv"


def hl_funding_cache_path(coin: str, start: str, end: str) -> str:
    return f"data/hl_funding_{coin}_{start}_{end}.csv"


def fetch_candles(coin: str, interval: str, start_ms: int, end_ms: int,
                  cache_path: str | None = None,
                  sleep_s: float = 0.15) -> list[Candle]:
    """Page ``candleSnapshot`` backward until ``start_ms`` or the API runs out."""
    if cache_path and Path(cache_path).exists():
        return _load_candle_csv(cache_path)

    coin = to_hl_coin(coin)
    by_t: dict[int, Candle] = {}
    cursor = end_ms
    empty_streak = 0
    while cursor > start_ms and empty_streak < 2:
        page_start = max(start_ms, cursor - _MAX_PAGE * _interval_ms(interval))
        raw = _post({"type": "candleSnapshot", "req": {
            "coin": coin, "interval": interval,
            "startTime": page_start, "endTime": cursor}})
        if not isinstance(raw, list) or not raw:
            empty_streak += 1
            cursor = page_start - 1
            time.sleep(sleep_s)
            continue
        empty_streak = 0
        for row in raw:
            t = int(row["t"])
            if t < start_ms or t > end_ms:
                continue
            by_t[t] = Candle(
                timestamp=t,
                open=float(row["o"]), high=float(row["h"]),
                low=float(row["l"]), close=float(row["c"]),
                volume=float(row["v"]),
                taker_buy_volume=None,  # HL snapshot has no CVD split
            )
        oldest = min(int(r["t"]) for r in raw)
        logger.info("HL {} {}: {} candles so far (back to {})",
                    coin, interval, len(by_t), oldest)
        if oldest >= cursor:
            break
        cursor = oldest - 1
        time.sleep(sleep_s)

    candles = [by_t[t] for t in sorted(by_t)]
    if cache_path and candles:
        _save_candle_csv(candles, cache_path)
        logger.info("Cached {} HL candles -> {}", len(candles), cache_path)
    return candles


def fetch_funding(coin: str, start_ms: int, end_ms: int,
                  cache_path: str | None = None,
                  sleep_s: float = 0.15) -> list[tuple[int, float]]:
    """Page ``fundingHistory`` forward from ``start_ms``."""
    if cache_path and Path(cache_path).exists():
        with open(cache_path, newline="") as f:
            return [(int(r["funding_time"]), float(r["funding_rate"]))
                    for r in csv.DictReader(f)]

    coin = to_hl_coin(coin)
    out: list[tuple[int, float]] = []
    cursor = start_ms
    while cursor <= end_ms:
        raw = _post({"type": "fundingHistory", "coin": coin, "startTime": cursor})
        if not isinstance(raw, list) or not raw:
            break
        advanced = False
        for row in raw:
            t = int(row["time"])
            if t < start_ms:
                continue
            if t > end_ms:
                cursor = end_ms + 1
                advanced = True
                break
            out.append((t, float(row["fundingRate"])))
            if t >= cursor:
                cursor = t + 1
                advanced = True
        if not advanced:
            break
        time.sleep(sleep_s)
        if len(raw) < 100:
            # API often returns up to 500; short page ⇒ near the end.
            if int(raw[-1]["time"]) >= end_ms:
                break

    # dedupe
    seen: set[int] = set()
    dedup: list[tuple[int, float]] = []
    for t, r in sorted(out):
        if t in seen:
            continue
        seen.add(t)
        dedup.append((t, r))
    if cache_path and dedup:
        Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
        with open(cache_path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["funding_time", "funding_rate"])
            w.writerows(dedup)
        logger.info("Cached {} HL funding rows -> {}", len(dedup), cache_path)
    return dedup


def _interval_ms(interval: str) -> int:
    units = {"m": 60_000, "h": 3_600_000, "d": 86_400_000}
    return int(interval[:-1]) * units[interval[-1]]


def _save_candle_csv(candles: list[Candle], path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", "open", "high", "low", "close", "volume"])
        for c in candles:
            w.writerow([c.timestamp, c.open, c.high, c.low, c.close, c.volume])


def _load_candle_csv(path: str) -> list[Candle]:
    with open(path, newline="") as f:
        return [Candle(timestamp=int(r["timestamp"]), open=float(r["open"]),
                       high=float(r["high"]), low=float(r["low"]),
                       close=float(r["close"]), volume=float(r["volume"]),
                       taker_buy_volume=None)
                for r in csv.DictReader(f)]
