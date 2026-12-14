"""Hyperliquid research feed helpers (no network)."""
from __future__ import annotations

from maya.data.hyperliquid import to_hl_coin
from maya.research.costs import PRESETS


def test_to_hl_coin_strips_quote_suffix():
    assert to_hl_coin("BTCUSDT") == "BTC"
    assert to_hl_coin("eth/usdc") == "ETH"
    assert to_hl_coin("SOL") == "SOL"


def test_hl_fee_presets_match_documented_round_trips():
    assert PRESETS["hl_sdk"].round_trip_bps == 6.0
    assert PRESETS["hl_mm"].round_trip_bps == 26.0
